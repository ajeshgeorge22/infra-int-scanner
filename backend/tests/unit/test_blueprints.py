import pytest
from conftest import BLUEPRINTS

from app.errors import ValidationFailedError
from app.services.blueprints import merge_models, parse_blueprint, safe_filename


def load(name: str):
    return parse_blueprint(name, (BLUEPRINTS / name).read_text(encoding="utf-8"))


def edges(model) -> set[tuple[str, str]]:
    return {(e.source, e.target) for e in model.edges}


def test_kubernetes_blueprint() -> None:
    fmt, model = load("kubernetes-inference-platform.yaml")
    model = merge_models([model])
    assert fmt == "kubernetes"
    workloads = {c.name: c for c in model.workloads()}
    assert set(workloads) == {"chat-gateway", "inference-engine", "vector-store"}
    engine = workloads["inference-engine"]
    assert engine.replicas == 3
    assert engine.containers[0].cpu_limit == 0.5
    assert engine.containers[0].memory_limit == 192 * 2**20
    assert workloads["vector-store"].containers[0].memory_limit is None
    assert edges(model) == {("chat-gateway", "vector-store"), ("chat-gateway", "inference-engine")}


def test_compose_blueprint() -> None:
    fmt, model = load("compose-streaming-service.yaml")
    assert fmt == "compose"
    workloads = {c.name: c for c in model.workloads()}
    assert workloads["video-edge"].replicas == 3
    assert workloads["video-edge"].containers[0].memory_limit == 512 * 2**20
    assert workloads["origin"].storage == ["origin-cache"]
    assert ("origin", "media-store") in edges(model)


def test_terraform_blueprint() -> None:
    fmt, model = load("terraform-data-platform.tf")
    assert fmt == "terraform"
    by_name = {c.name: c for c in model.components}
    assert by_name["ingest_worker"].replicas == 2
    assert by_name["warehouse"].role == "storage"
    assert ("transform_job", "warehouse") in edges(model)


def test_helm_values() -> None:
    fmt, model = load("helm-values-inference.yaml")
    assert fmt == "helm_values"
    component = model.workloads()[0]
    assert (component.name, component.replicas, component.autoscaling) == (
        "inference-engine",
        2,
        {"min": 2, "max": 6},
    )


def test_architecture_document_edges() -> None:
    _, model = load("architecture-notes.md")
    assert edges(model) >= {("chat-gateway", "inference-engine"), ("chat-gateway", "vector-store")}


def test_helm_template_is_not_rendered() -> None:
    text = """apiVersion: apps/v1
kind: Deployment
metadata:
  name: {{ include "x.fullname" . }}
spec:
  replicas: {{ .Values.replicaCount }}
  template:
    spec:
      containers:
        - name: app
          image: "{{ .Values.image }}"
"""
    fmt, model = parse_blueprint("deployment.yaml", text)
    assert fmt == "helm_template"
    assert model.workloads()[0].name == "deployment"
    assert model.workloads()[0].containers[0].image is None
    assert any("not rendered" in w for w in model.warnings)


def test_hpa_in_another_file_is_attached() -> None:
    _, workload = parse_blueprint(
        "a.yaml", "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: api}\nspec: {}"
    )
    _, scaler = parse_blueprint(
        "b.yaml",
        "apiVersion: autoscaling/v2\nkind: HorizontalPodAutoscaler\nmetadata: {name: api-hpa}\n"
        "spec: {scaleTargetRef: {name: api}, minReplicas: 2, maxReplicas: 5}",
    )
    merged = merge_models([workload, scaler])
    assert merged.workloads()[0].autoscaling == {"min": 2, "max": 5}
    assert merged.workloads()[0].replicas == 1  # The Kubernetes default.


def test_python_objects_in_yaml_are_refused() -> None:
    with pytest.raises(ValidationFailedError, match="not valid YAML"):
        parse_blueprint("x.yaml", "apiVersion: v1\nkind: !!python/object/apply:os.system ['echo hi']")


def test_alias_bomb_is_refused() -> None:
    lines = ["a0: &a0 [x, x]"] + [f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 9)}]" for i in range(1, 20)]
    with pytest.raises(ValidationFailedError, match="too many aliases"):
        parse_blueprint("x.yaml", "\n".join(lines))


@pytest.mark.parametrize("text", ["a: [1, 2", "\t- bad"])
def test_invalid_yaml_reports_a_clear_error(text: str) -> None:
    with pytest.raises(ValidationFailedError, match="not valid YAML"):
        parse_blueprint("x.yaml", text)


def test_unrecognized_structure_is_a_warning() -> None:
    fmt, model = parse_blueprint("x.yaml", "foo: 1")
    assert fmt == "unknown" and model.warnings


@pytest.mark.parametrize(
    ("given", "expected"),
    [("../../etc/app.yaml", "app.yaml"), (r"C:\tmp\v.tf", "v.tf"), ("a<b>.md", "a_b_.md")],
)
def test_safe_filename(given: str, expected: str) -> None:
    assert safe_filename(given) == expected


@pytest.mark.parametrize("name", ["run.sh", "", "x.exe"])
def test_unsupported_files_are_refused(name: str) -> None:
    with pytest.raises(ValidationFailedError):
        safe_filename(name)
