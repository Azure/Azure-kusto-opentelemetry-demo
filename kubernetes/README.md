# Kubernetes deployment with gRPC TLS

For this fork, `kubectl apply -k kubernetes` is the supported Kubernetes
deployment path. Do not apply `opentelemetry-demo.yaml` directly: it is the
generated upstream base manifest and selects upstream frontend, checkout, and
payment images that do not include this fork's gRPC TLS changes. The Kustomize
overlay combines that base with the TLS-enabled images and their required
certificate mounts.

1. Build the three images from this checkout and make them available to your
   cluster. For a local cluster, tag and load them as `otel-demo-frontend:tls`,
   `otel-demo-checkoutservice:tls`, and `otel-demo-paymentservice:tls`:

   ```sh
   docker compose build frontend checkoutservice paymentservice
   docker tag ghcr.io/open-telemetry/demo:latest-frontend otel-demo-frontend:tls
   docker tag ghcr.io/open-telemetry/demo:latest-checkoutservice otel-demo-checkoutservice:tls
   docker tag ghcr.io/open-telemetry/demo:latest-paymentservice otel-demo-paymentservice:tls
   ```

   For kind, run `kind load docker-image otel-demo-frontend:tls
   otel-demo-checkoutservice:tls otel-demo-paymentservice:tls` (add `--name` if
   your cluster has a custom name).

   For a remote cluster, push the images to a registry it can pull from and map
   each local image name to its registry image in `kustomization.yaml`, for example:

   ```yaml
   images:
     - name: otel-demo-frontend
       newName: registry.example.com/demo/frontend
       newTag: "1.0.0"
   ```

2. Obtain two server certificates, both signed by the CA that the clients will
   trust. The checkout certificate must have the DNS SAN
   `opentelemetry-demo-checkoutservice`, and the payment certificate must have
   `opentelemetry-demo-paymentservice`. Use your existing PKI or, for a local
   demo only, generate a CA and leaf certificates in a private temporary directory:

   ```sh
   set -eu
   umask 077
   certs=$(mktemp -d)
   trap 'rm -f "$certs"/ca.crt "$certs"/ca.key "$certs"/checkoutservice.* "$certs"/paymentservice.*; rmdir "$certs"' EXIT

   openssl req -x509 -newkey rsa:3072 -nodes -days 31 -sha256 \
     -subj '/CN=Demo gRPC CA' -addext 'basicConstraints=critical,CA:TRUE' \
     -keyout "$certs/ca.key" -out "$certs/ca.crt"
   for service in checkoutservice paymentservice; do
     name="opentelemetry-demo-$service"
     openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$name" \
       -keyout "$certs/$service.key" -out "$certs/$service.csr"
     printf 'subjectAltName=DNS:%s\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n' "$name" \
       > "$certs/$service.ext"
     openssl x509 -req -in "$certs/$service.csr" -CA "$certs/ca.crt" \
       -CAkey "$certs/ca.key" -set_serial "0x$(openssl rand -hex 16)" \
       -days 30 -sha256 -extfile "$certs/$service.ext" -out "$certs/$service.crt"
   done
   ```

3. In the same shell, create the namespace and certificate resources, then apply
   the overlay from the repository root. If using your own PKI, point `certs` at
   the directory containing the CA bundle and server certificate/key pairs named
   as below. Do not copy the CA signing key into the cluster.

   ```sh
   kubectl create namespace otel-demo --dry-run=client -o yaml | kubectl apply -f -
   kubectl -n otel-demo create configmap grpc-ca --from-file=ca.crt="$certs/ca.crt" \
     --dry-run=client -o yaml | kubectl apply --server-side -f -
   for service in checkoutservice paymentservice; do
     kubectl -n otel-demo create secret tls "$service-grpc-tls" \
       --cert="$certs/$service.crt" --key="$certs/$service.key" \
       --dry-run=client -o yaml | kubectl apply --server-side -f -
   done
   kubectl apply -k kubernetes
   ```

After replacing server certificates signed by the same CA, restart the checkout
and payment deployments to reload them. When rotating the CA, first add the new
CA to the trust bundle and restart frontend and checkout. Then replace the server
certificates and restart checkout and payment. Once both serve the new
certificates, remove the old CA and restart frontend and checkout again.

## Testing

From the repository root, render and test the overlay without a cluster. The
tests require Python 3, PyYAML, and `kubectl`:

```sh
python -m unittest discover -s test/kubernetes -v
```

For the end-to-end test, deploy the overlay as above to a disposable cluster
with a dedicated kubeconfig. The test verifies both gRPC certificates and
places a synthetic order through the frontend:

```sh
KUBERNETES_TEST_KUBECONFIG=/path/to/test-kubeconfig \
  python -m unittest discover -s test/kubernetes -v
```
