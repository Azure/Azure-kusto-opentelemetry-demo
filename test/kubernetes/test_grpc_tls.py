# Copyright The OpenTelemetry Authors
# SPDX-License-Identifier: Apache-2.0

import json
import os
from pathlib import Path
import subprocess
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[2]
NAMESPACE = "otel-demo"
PREFIX = "opentelemetry-demo-"
KUBECONFIG = os.environ.get("KUBERNETES_TEST_KUBECONFIG")


class ManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rendered = subprocess.check_output(
            ["kubectl", "kustomize", str(ROOT / "kubernetes")], text=True, timeout=30
        )
        cls.resources = {
            (resource["kind"], resource["metadata"]["name"]): resource
            for resource in yaml.safe_load_all(rendered)
            if resource
        }

    def workload(self, service):
        deployment = self.resources["Deployment", PREFIX + service]
        self.assertEqual(deployment["metadata"]["namespace"], NAMESPACE)
        pod = deployment["spec"]["template"]["spec"]
        container = next(c for c in pod["containers"] if c["name"] == service)
        return pod, container

    def mounted_volume(self, pod, container, path):
        mount = next(m for m in container["volumeMounts"] if m["mountPath"] == path)
        self.assertTrue(mount["readOnly"])
        return next(v for v in pod["volumes"] if v["name"] == mount["name"])

    def test_clients_trust_the_shared_ca_and_use_the_expected_service_dns(self):
        for client, server, variable in (
            ("frontend", "checkoutservice", "CHECKOUT_SERVICE_ADDR"),
            ("checkoutservice", "paymentservice", "PAYMENT_SERVICE_ADDR"),
        ):
            with self.subTest(client=client):
                pod, container = self.workload(client)
                ca = self.mounted_volume(pod, container, "/run/grpc-ca")
                self.assertEqual(ca["configMap"]["name"], "grpc-ca")
                target = next(e["value"] for e in container["env"] if e["name"] == variable)
                service = self.resources["Service", PREFIX + server]
                self.assertEqual(service["metadata"]["namespace"], NAMESPACE)
                self.assertIn(target, [
                    f"{service['metadata']['name']}:{port['port']}"
                    for port in service["spec"]["ports"]
                ])

    def test_server_keys_are_isolated_and_readable_by_the_intended_process(self):
        grpc_secrets = {"checkoutservice-grpc-tls", "paymentservice-grpc-tls"}

        def mounted_grpc_secrets(pod):
            return grpc_secrets.intersection(
                v["secret"]["secretName"] for v in pod["volumes"] if "secret" in v
            )

        frontend, _ = self.workload("frontend")
        self.assertFalse(mounted_grpc_secrets(frontend))

        for server, mode in (("checkoutservice", 0o400), ("paymentservice", 0o440)):
            with self.subTest(server=server):
                pod, container = self.workload(server)
                volume = self.mounted_volume(pod, container, "/run/grpc-tls")
                self.assertEqual(
                    mounted_grpc_secrets(pod),
                    {server + "-grpc-tls"},
                )
                secret = volume["secret"]
                self.assertEqual(secret["secretName"], server + "-grpc-tls")
                self.assertEqual(
                    {item["key"]: item["path"] for item in secret["items"]},
                    {"tls.crt": "server.crt", "tls.key": "server.key"},
                )
                self.assertEqual(secret["defaultMode"], mode)
                if server == "paymentservice":
                    self.assertTrue(container["securityContext"]["runAsNonRoot"])
                    self.assertEqual(pod["securityContext"]["fsGroup"], 1000)


@unittest.skipUnless(KUBECONFIG, "set KUBERNETES_TEST_KUBECONFIG for the cluster test")
class CheckoutE2ETest(unittest.TestCase):
    def test_synthetic_checkout_over_both_tls_hops(self):
        kubectl = ["kubectl", "--kubeconfig", KUBECONFIG, "-n", NAMESPACE]
        for service in (
            "checkoutservice", "paymentservice", "frontend", "cartservice",
            "currencyservice", "productcatalogservice", "shippingservice",
            "quoteservice", "emailservice",
        ):
            subprocess.run(
                kubectl + ["rollout", "status", "deployment/" + PREFIX + service, "--timeout=6m"],
                check=True,
                timeout=380,
            )

        fixture_path = ROOT / "test" / "tracetesting" / "frontend-service" / "06-checking-out-cart.yaml"
        fixture = yaml.safe_load(fixture_path.read_text(encoding="utf-8"))
        order = json.loads(fixture["spec"]["trigger"]["httpRequest"]["body"])
        script = """
const assert = require('node:assert/strict');
const { randomUUID } = require('node:crypto');
const { readFileSync } = require('node:fs');
const { setTimeout: delay } = require('node:timers/promises');
const tls = require('node:tls');
const order = ORDER_FIXTURE;
const ca = readFileSync('/run/grpc-ca/ca.crt');
order.userId = randomUUID();

function verifyTLS(host) {
  return new Promise((resolve, reject) => {
    const socket = tls.connect({
      host, servername: host, port: 8080, ca, ALPNProtocols: ['h2'],
    }, () => {
      socket.end();
      if (socket.alpnProtocol !== 'h2') reject(new Error(`${host} did not negotiate HTTP/2`));
      else resolve();
    });
    socket.setTimeout(10000, () => socket.destroy(new Error(`TLS timeout for ${host}`)));
    socket.once('error', reject);
  });
}

const post = (path, body) => fetch('http://127.0.0.1:8080' + path, {
  method: 'POST',
  headers: { 'content-type': 'application/json', baggage: 'synthetic_request=true' },
  body: JSON.stringify(body),
  signal: AbortSignal.timeout(20000),
});

async function waitForCart() {
  const url = `http://127.0.0.1:8080/api/cart?sessionId=${order.userId}&currencyCode=USD`;
  let lastError;
  for (let attempt = 0; attempt < 15; attempt++) {
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(2000) });
      await response.body?.cancel();
      if (response.ok) return;
      lastError = new Error(`Cart readiness returned HTTP ${response.status}`);
    } catch (err) {
      lastError = err;
    }
    await delay(1000);
  }
  throw lastError;
}

(async () => {
  await waitForCart();
  await Promise.all(['checkoutservice', 'paymentservice'].map(
    service => verifyTLS('opentelemetry-demo-' + service)
  ));
  const cart = await post('/api/cart', {
    userId: order.userId, item: { productId: 'OLJCESPC7Z', quantity: 1 },
  });
  assert.equal(cart.status, 200, 'add to cart');
  const checkout = await post('/api/checkout?currencyCode=USD', order);
  assert.equal(checkout.status, 200, 'checkout');
  const result = await checkout.json();
  assert.ok(result.orderId);
  assert.equal(result.items.length, 1);
})().catch(err => { console.error(err); process.exitCode = 1; });
"""
        subprocess.run(
            kubectl + ["exec", "-i", "deployment/" + PREFIX + "frontend", "--", "node"],
            input=script.replace("ORDER_FIXTURE", json.dumps(order)),
            text=True,
            check=True,
            timeout=110,
        )
