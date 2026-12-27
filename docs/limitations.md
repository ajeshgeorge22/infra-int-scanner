# Limitations

## Security and operation

- **No user accounts.** Anyone who reaches the dashboard can read all scans, change connections and make the backend
  send requests to addresses of their choice. All ports are therefore bound to your own machine. To share it, put a
  reverse proxy with authentication and TLS in front, and set `ALLOWED_HOSTS`.
- **One encryption key.** `APP_SECRET_KEY` protects stored credentials against a leaked database, not against someone
  who can also read `.env`. There is no key rotation.
- Redaction works by pattern and can miss unusual secrets.
- Kubernetes tokens are not renewed automatically.

## Analysis

- Rules use fixed thresholds that you can change. There is no learned baseline or anomaly detection.
- A scan describes one time window. Problems outside of it are not seen.
- Percentiles are estimated from histogram buckets.
- Correlation shows that problems happened together. It does not prove a cause.
- The Kubernetes connector reads current state. Old events expire in the cluster, usually after one hour.
- Service-to-service data needs metrics from the calling service. There is no tracing, packet capture or routing
  analysis.
- Corrective measures are general guidance with measured figures. The platform cannot know every constraint of your
  system, so review each change before you apply it.
- A correction is checked by rule. If the next scan covers a quiet period, a load problem may look corrected.
- Use per workload and node needs the container metrics of the kubelet.
- Bandwidth is not compared with a capacity unless a metric for the capacity is mapped.

## Blueprints

- Helm templates and Terraform modules are not evaluated, so values computed at run time are unknown.
- Architecture images are not supported.
- Text documents are read with simple patterns, and the result has lower confidence.

## Not verified

- Splunk, OpenAI, Anthropic, Ollama and GPU metrics have not been tested against real services, only against local
  stand-ins or recorded shapes.
- Managed clusters such as EKS, GKE and AKS have not been tested. They usually need a service account token, because
  kubeconfig files that start a sign-in program are refused.
- Large systems have not been measured. A scan accepts at most 2,000 evidence items and 100 series per query, and
  reports what it cut off.
