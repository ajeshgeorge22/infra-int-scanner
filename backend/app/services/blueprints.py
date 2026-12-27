"""Blueprint parsing.

Uploads are untrusted data. They are only ever parsed: no templates are rendered, no includes are
followed and no commands are run. Whatever cannot be understood becomes a warning.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from pathlib import PurePosixPath
from typing import Any, Literal

import hcl2
import yaml

from app.errors import ValidationFailedError
from app.models.domain import BlueprintComponent, BlueprintEdge, BlueprintModel, ContainerSpec
from app.models.quantity import parse_bytes, parse_compose_bytes, parse_cpu

ALLOWED_SUFFIXES = {".yaml", ".yml", ".json", ".tpl", ".tf", ".md", ".markdown", ".txt", ".mmd"}
MAX_DOCUMENTS = 200
MAX_ALIASES = 100
MAX_NODES = 100_000
MAX_LINES = 20_000


class _BoundedLoader(yaml.SafeLoader):
    """SafeLoader that refuses alias bombs and oversized documents."""

    def __init__(self, stream: Any) -> None:
        super().__init__(stream)
        self._aliases = 0
        self._nodes = 0

    def compose_node(self, parent: Any, index: Any) -> Any:
        self._nodes += 1
        if self.check_event(yaml.AliasEvent):
            self._aliases += 1
        if self._aliases > MAX_ALIASES or self._nodes > MAX_NODES:
            raise ValidationFailedError("The YAML file is too large or uses too many aliases.")
        return super().compose_node(parent, index)


def load_yaml(text: str) -> list[Any]:
    try:
        docs: list[Any] = []
        for doc in yaml.load_all(text, Loader=_BoundedLoader):
            docs.append(doc)
            if len(docs) > MAX_DOCUMENTS:
                raise ValidationFailedError(f"The file has more than {MAX_DOCUMENTS} YAML documents.")
        return docs
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" near line {mark.line + 1}" if mark else ""
        raise ValidationFailedError(f"The file is not valid YAML{where}.") from exc
    except RecursionError as exc:
        raise ValidationFailedError("The YAML file is nested too deeply.") from exc


def safe_filename(name: str) -> str:
    base = PurePosixPath(name.replace("\\", "/")).name
    cleaned = re.sub(r"[^\w.\- ]", "_", base).strip(". ")[:150]
    if not cleaned:
        raise ValidationFailedError("The file needs a name.")
    if PurePosixPath(cleaned).suffix.lower() not in ALLOWED_SUFFIXES:
        raise ValidationFailedError(
            f"Unsupported file type. Use one of: {', '.join(sorted(ALLOWED_SUFFIXES))}.",
            code="unsupported_file_type",
        )
    return cleaned


def detect_format(filename: str, text: str) -> str:
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix == ".tf":
        return "terraform"
    if suffix in {".md", ".markdown", ".txt", ".mmd"}:
        return "document"
    if suffix == ".tpl" or re.search(
        r"\{\{-?\s*(?:\.|include|if|range|with|end|template|toYaml|define|\$)", text
    ):
        return "helm_template"
    docs = [d for d in load_yaml(text) if isinstance(d, dict)]
    if any("apiVersion" in d and "kind" in d for d in docs):
        return "kubernetes"
    first = docs[0] if docs else {}
    services = first.get("services")
    if isinstance(services, dict) and any(
        isinstance(s, dict) and {"image", "build"} & set(s) for s in services.values()
    ):
        return "compose"
    if isinstance(services, list) or "dependencies" in first:
        return "dependency_map"
    if PurePosixPath(filename).name.startswith("values") or {"replicaCount", "image", "resources"} & set(
        first
    ):
        return "helm_values"
    return "unknown"


def parse_blueprint(filename: str, text: str) -> tuple[str, BlueprintModel]:
    if text.count("\n") > MAX_LINES:
        raise ValidationFailedError(f"The file has more than {MAX_LINES} lines.")
    fmt = detect_format(filename, text)
    model = BlueprintModel(documents=[filename])
    if fmt == "terraform":
        _terraform(filename, text, model)
    elif fmt == "document":
        _document(filename, text, model)
    elif fmt == "helm_template":
        _helm_template(filename, text, model)
    elif fmt == "kubernetes":
        for index, doc in enumerate(load_yaml(text), 1):
            if isinstance(doc, dict):
                _kubernetes(doc, f"{filename}#{index}", model)
    elif fmt == "compose":
        _compose(load_yaml(text)[0], filename, model)
    elif fmt == "dependency_map":
        _dependency_map(load_yaml(text)[0], filename, model)
    elif fmt == "helm_values":
        _helm_values(load_yaml(text)[0], filename, model)
    else:
        model.warnings.append(f"{filename}: the structure was not recognized, so nothing was extracted.")
    model.edges = list({(e.source, e.target, e.kind): e for e in reversed(model.edges)}.values())[::-1]
    return fmt, model


def merge_models(models: Iterable[BlueprintModel]) -> BlueprintModel:
    merged = BlueprintModel()
    for model in models:
        merged.components += model.components
        merged.edges += model.edges
        merged.warnings += model.warnings
        merged.documents += model.documents
    # Attach autoscaling declared in one file to a workload declared in another.
    scalers = {c.name: c for c in merged.components if c.kind == "HorizontalPodAutoscaler"}
    for component in merged.workloads():
        if component.autoscaling is None and component.name in scalers:
            component.autoscaling = scalers[component.name].autoscaling
    # Point edges aimed at a Service to the workload behind it.
    alias = {}
    for service in (c for c in merged.components if c.role == "service"):
        for workload in merged.workloads():
            if service.selector and service.selector.items() <= workload.selector.items():
                alias[service.name] = workload.name
                break
    for edge in merged.edges:
        edge.target = alias.get(edge.target, edge.target)
    return merged


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _sequence(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


# --- Kubernetes ---

_HOST_IN_VALUE = re.compile(
    r"^(?:[a-z][a-z0-9+.-]*://)?(?:[^@/\s]*@)?([a-z0-9][a-z0-9-]*)(?:\.[a-z0-9.-]+)?:\d{2,5}(?:/|$)", re.I
)


def _env_targets(env: Iterable[tuple[str, Any]]) -> Iterable[str]:
    """Service hosts in values such as http://inference-engine:8080."""
    for _, value in env:
        for part in str(value or "").split(","):
            match = _HOST_IN_VALUE.match(part.strip())
            if match and match.group(1).lower() not in ("localhost", "0", "127"):
                yield match.group(1).lower()


def _kubernetes(doc: dict[str, Any], source: str, model: BlueprintModel) -> None:
    kind = str(doc.get("kind", ""))
    if kind == "List":
        for i, item in enumerate(_sequence(doc.get("items")), 1):
            if isinstance(item, dict):
                _kubernetes(item, f"{source}.{i}", model)
        return
    meta, spec = _mapping(doc.get("metadata")), _mapping(doc.get("spec"))
    name = str(meta.get("name") or "unnamed")
    namespace = meta.get("namespace")
    if kind in ("Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job", "CronJob", "Pod"):
        if kind == "CronJob":
            spec = _mapping(_mapping(spec.get("jobTemplate")).get("spec"))
        template = {"spec": spec, "metadata": meta} if kind == "Pod" else _mapping(spec.get("template"))
        pod = _mapping(template.get("spec"))
        containers = []
        for c in (_mapping(c) for c in _sequence(pod.get("containers"))):
            res = _mapping(c.get("resources"))
            req, lim = _mapping(res.get("requests")), _mapping(res.get("limits"))
            containers.append(
                ContainerSpec(
                    name=str(c.get("name", "container")),
                    image=str(c["image"]) if c.get("image") else None,
                    cpu_request=parse_cpu(req.get("cpu")),
                    cpu_limit=parse_cpu(lim.get("cpu")),
                    memory_request=parse_bytes(req.get("memory")),
                    memory_limit=parse_bytes(lim.get("memory")),
                    readiness_probe="readinessProbe" in c,
                    liveness_probe="livenessProbe" in c,
                )
            )
            env = [(str(e.get("name")), e.get("value")) for e in map(_mapping, _sequence(c.get("env")))]
            for target in _env_targets(env):
                if target != name:
                    model.edges.append(
                        BlueprintEdge(source=name, target=target, kind="env_reference", declared_in=source)
                    )
        storage = [
            str(_mapping(v["persistentVolumeClaim"]).get("claimName"))
            for v in map(_mapping, _sequence(pod.get("volumes")))
            if "persistentVolumeClaim" in v
        ] + [
            str(_mapping(v.get("metadata")).get("name"))
            for v in map(_mapping, _sequence(spec.get("volumeClaimTemplates")))
        ]
        replicas = _int(spec.get("replicas"))
        if replicas is None and kind in ("Deployment", "StatefulSet"):
            replicas = 1  # The API default.
        model.components.append(
            BlueprintComponent(
                name=name,
                kind=kind,
                namespace=namespace,
                replicas=replicas,
                containers=containers,
                storage=storage,
                restart_policy=pod.get("restartPolicy"),
                source=source,
                selector={
                    str(k): str(v)
                    for k, v in _mapping(_mapping(template.get("metadata")).get("labels")).items()
                },
            )
        )
        depends = _mapping(meta.get("annotations")).get("infra-intelligence/depends-on")
        for target in str(depends or "").split(","):
            if target.strip():
                model.edges.append(BlueprintEdge(source=name, target=target.strip(), declared_in=source))
    elif kind == "Service":
        model.components.append(
            BlueprintComponent(
                name=name,
                kind=kind,
                namespace=namespace,
                role="service",
                source=source,
                selector={str(k): str(v) for k, v in _mapping(spec.get("selector")).items()},
                ports=[str(_mapping(p).get("port")) for p in _sequence(spec.get("ports"))],
            )
        )
    elif kind == "HorizontalPodAutoscaler":
        target = str(_mapping(spec.get("scaleTargetRef")).get("name") or name)
        model.components.append(
            BlueprintComponent(
                name=target,
                kind=kind,
                namespace=namespace,
                role="other",
                source=source,
                autoscaling={"min": spec.get("minReplicas", 1), "max": spec.get("maxReplicas")},
            )
        )
    elif kind == "PersistentVolumeClaim":
        model.components.append(
            BlueprintComponent(name=name, kind=kind, namespace=namespace, role="storage", source=source)
        )
    elif kind == "Ingress":
        model.components.append(
            BlueprintComponent(name=name, kind=kind, namespace=namespace, role="other", source=source)
        )
        for rule in map(_mapping, _sequence(spec.get("rules"))):
            for path in map(_mapping, _sequence(_mapping(rule.get("http")).get("paths"))):
                service = _mapping(_mapping(path.get("backend")).get("service")).get("name")
                if service:
                    model.edges.append(
                        BlueprintEdge(source=name, target=str(service), kind="routes_to", declared_in=source)
                    )


# --- Compose ---


def _compose(doc: dict[str, Any], source: str, model: BlueprintModel) -> None:
    for name, raw in _mapping(doc.get("services")).items():
        svc = _mapping(raw)
        deploy = _mapping(svc.get("deploy"))
        res = _mapping(deploy.get("resources"))
        lim, req = _mapping(res.get("limits")), _mapping(res.get("reservations"))
        health = svc.get("healthcheck")
        has_health = isinstance(health, dict) and not health.get("disable")
        volumes = [
            v.split(":")[0] if isinstance(v, str) else str(_mapping(v).get("source", ""))
            for v in _sequence(svc.get("volumes"))
        ]
        model.components.append(
            BlueprintComponent(
                name=str(name),
                kind="ComposeService",
                replicas=_int(deploy.get("replicas")) or _int(svc.get("scale")) or 1,
                containers=[
                    ContainerSpec(
                        name=str(name),
                        image=str(svc["image"]) if svc.get("image") else None,
                        cpu_request=parse_cpu(req.get("cpus")),
                        cpu_limit=parse_cpu(lim.get("cpus") or svc.get("cpus")),
                        memory_request=parse_compose_bytes(req.get("memory")),
                        memory_limit=parse_compose_bytes(lim.get("memory") or svc.get("mem_limit")),
                        readiness_probe=has_health,
                        liveness_probe=None,  # Compose has a single health check.
                    )
                ],
                storage=[v for v in volumes if v and not v.startswith((".", "/", "~", "$"))],
                ports=[
                    str(_mapping(p).get("published") if isinstance(p, dict) else p)
                    for p in _sequence(svc.get("ports"))
                ],
                restart_policy=str(svc["restart"]) if svc.get("restart") else None,
                source=f"{source}#services.{name}",
            )
        )
        depends = svc.get("depends_on")
        targets = list(depends) if isinstance(depends, dict | list) else []
        for target in targets:
            model.edges.append(BlueprintEdge(source=str(name), target=str(target), declared_in=source))
        env = svc.get("environment")
        pairs = (
            [(str(k), v) for k, v in env.items()]
            if isinstance(env, dict)
            else [tuple(str(e).split("=", 1)) for e in _sequence(env) if "=" in str(e)]
        )
        for target in _env_targets(pairs):  # type: ignore[arg-type]
            if target != name and target not in map(str, targets):
                model.edges.append(
                    BlueprintEdge(source=str(name), target=target, kind="env_reference", declared_in=source)
                )


# --- Helm ---


def _helm_values(doc: Any, source: str, model: BlueprintModel) -> None:
    values = _mapping(doc)

    def add(name: str, block: dict[str, Any]) -> None:
        image = block.get("image")
        tag = f"{image.get('repository', '')}:{image.get('tag', '')}" if isinstance(image, dict) else image
        res = _mapping(block.get("resources"))
        req, lim = _mapping(res.get("requests")), _mapping(res.get("limits"))
        scaling = _mapping(block.get("autoscaling"))
        model.components.append(
            BlueprintComponent(
                name=name,
                kind="HelmValues",
                source=source,
                replicas=_int(block.get("replicaCount")) or _int(block.get("replicas")),
                containers=[
                    ContainerSpec(
                        name=name,
                        image=str(tag) if tag else None,
                        cpu_request=parse_cpu(req.get("cpu")),
                        cpu_limit=parse_cpu(lim.get("cpu")),
                        memory_request=parse_bytes(req.get("memory")),
                        memory_limit=parse_bytes(lim.get("memory")),
                    )
                ],
                autoscaling={"min": scaling.get("minReplicas"), "max": scaling.get("maxReplicas")}
                if scaling.get("enabled")
                else None,
            )
        )

    marks = {"image", "replicaCount", "resources", "replicas"}
    if marks & set(values):
        name = values.get("fullnameOverride") or values.get("nameOverride") or PurePosixPath(source).stem
        add(str(name), values)
    for key, block in values.items():
        if (
            key not in ("image", "resources", "autoscaling")
            and isinstance(block, dict)
            and marks & set(block)
        ):
            add(str(key), block)
    model.warnings.append(
        f"{source}: values were read without rendering the chart, so chart defaults are not included."
    )


def _helm_template(filename: str, text: str, model: BlueprintModel) -> None:
    """Best effort: drop control lines, turn expressions into a placeholder and parse what is left."""
    kept = []
    for line in text.splitlines():
        if re.match(r"^\s*(?:-\s*)?\{\{.*\}\}\s*$", line):
            continue
        kept.append(re.sub(r"[\"']?\{\{.*?\}\}[\"']?", "templated", line))
    try:
        docs = load_yaml("\n".join(kept))
    except ValidationFailedError:
        kinds = re.findall(r"^kind:\s*(\w+)", text, re.M)
        model.warnings.append(
            f"{filename}: the template could not be read without rendering. Resource kinds present: "
            f"{', '.join(kinds) or 'none'}. Upload the output of `helm template` for a full analysis."
        )
        return
    for index, doc in enumerate(docs, 1):
        if isinstance(doc, dict) and "kind" in doc:
            _kubernetes(doc, f"{filename}#{index}", model)
    # Placeholders would otherwise look like real names.
    for component in model.components:
        if "templated" in component.name:
            component.name = component.name.replace("templated", PurePosixPath(filename).stem, 1)
        component.selector = {k: v for k, v in component.selector.items() if "templated" not in v}
        for container in component.containers:
            if container.image and "templated" in container.image:
                container.image = None
    model.warnings.append(f"{filename}: templated values were not rendered and are treated as unknown.")


# --- Terraform ---


def _unquote(value: Any) -> str:
    return str(value).strip('"')


_TF_REF = re.compile(r"\b((?:aws|google|azurerm|kubernetes|helm|digitalocean)_[a-z0-9_]+)\.([A-Za-z_][\w-]*)")


def _terraform(filename: str, text: str, model: BlueprintModel) -> None:
    try:
        doc = hcl2.load(io.StringIO(text))
    except Exception as exc:
        raise ValidationFailedError("The file is not valid Terraform (HCL).") from exc
    names: dict[tuple[str, str], str] = {}
    bodies: list[tuple[str, str, dict[str, Any]]] = []
    for block in doc.get("resource", []):
        for rtype, instances in block.items():
            for rname, body in _mapping(instances).items():
                key = (_unquote(rtype), _unquote(rname))
                names[key] = key[1]
                bodies.append((*key, _mapping(body)))
    for rtype, rname, body in bodies:
        count = None
        for field in ("desired_count", "desired_capacity", "node_count", "count", "replicas"):
            if (count := _int(body.get(field))) is not None:
                break
        role: Literal["workload", "storage", "node", "other"]
        if re.search(r"db_|rds|sql|bucket|volume|disk|elasticache|redis|dynamodb|storage", rtype):
            role = "storage"
        elif re.search(r"instance|node|cluster|autoscaling", rtype):
            role = "node"
        elif re.search(r"deployment|service|function|lambda|container|task|helm_release", rtype):
            role = "workload"
        else:
            role = "other"
        model.components.append(
            BlueprintComponent(
                name=rname,
                kind=rtype,
                role=role,
                replicas=count,
                source=f"{filename}#{rtype}.{rname}",
            )
        )
        for ref_type, ref_name in set(_TF_REF.findall(str(body))):
            if (ref_type, ref_name) in names and (ref_type, ref_name) != (rtype, rname):
                model.edges.append(
                    BlueprintEdge(source=rname, target=ref_name, kind="references", declared_in=filename)
                )
    model.warnings.append(f"{filename}: variables and modules were not evaluated.")


# --- Dependency maps and documents ---


def _dependency_map(doc: Any, source: str, model: BlueprintModel) -> None:
    root = _mapping(doc)
    for svc in map(_mapping, _sequence(root.get("services"))):
        name = svc.get("name")
        if not name:
            continue
        model.components.append(
            BlueprintComponent(
                name=str(name), kind="DeclaredService", replicas=_int(svc.get("replicas")), source=source
            )
        )
        for target in _sequence(svc.get("depends_on") or svc.get("dependencies")):
            model.edges.append(BlueprintEdge(source=str(name), target=str(target), declared_in=source))
    deps = root.get("dependencies")
    if isinstance(deps, dict):
        for name, targets in deps.items():
            for target in _sequence(targets):
                model.edges.append(BlueprintEdge(source=str(name), target=str(target), declared_in=source))


_NAME = r"[A-Za-z][\w-]{1,60}"
_ARROW = re.compile(
    rf"^\s*[-*]?\s*`?({_NAME})`?(?:[\[({{]+[^\])}}]*[\])}}]+)?\s*"
    rf"(?:--?>|==>|-\.->|→|--?[^->\n]{{1,60}}--?>)\s*(?:\|[^|\n]{{0,80}}\|\s*)?`?({_NAME})`?"
)
_PROSE = re.compile(
    rf"`({_NAME})`\s+(?:depends on|calls|talks to|reads from|writes to|connects to)\s+`({_NAME})`", re.I
)


def _document(filename: str, text: str, model: BlueprintModel) -> None:
    for line in text.splitlines():
        line = line[:500]
        pairs = _PROSE.findall(line)
        if match := _ARROW.match(line):
            pairs.append(match.groups())
        for source, target in pairs:
            model.edges.append(
                BlueprintEdge(source=source, target=target, kind="described", declared_in=filename)
            )
    model.warnings.append(
        f"{filename}: only explicit relationships (arrows and `a` depends on `b`) are read from documents."
    )
