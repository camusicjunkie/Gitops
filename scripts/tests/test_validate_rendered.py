"""Fixture tests for scripts/validate-rendered, run through its command line with --root.

The script renders each cluster with kubectl kustomize, flux envsubst and the Flux
Operator CLI, then validates the output with flux-schema. These tests need those tools,
as the flux-operator-cli image or the flux CLI with its operator and schema plugins; they
are skipped where they are missing. flux-schema reads the default catalog from GitHub
unless FLUX_SCHEMA_LOCATION points at a local copy, such as the image's /catalog/latest.
"""
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "validate-rendered").replace(os.sep, "/")


def find_sh():
    """Return a POSIX sh: the one on PATH, or on Windows Git for Windows' own (never WSL's bash)."""
    if shutil.which("sh"):
        return shutil.which("sh")
    git = shutil.which("git")
    if git:
        candidate = os.path.join(os.path.dirname(os.path.dirname(git)), "usr", "bin", "sh.exe")
        if os.path.exists(candidate):
            return candidate
    return None


SH = find_sh()
# Git for Windows' sh finds its own tools (dirname, mktemp, awk) only with its folder on PATH.
ENV = dict(os.environ, PATH=os.path.dirname(SH) + os.pathsep + os.environ["PATH"]) if SH else None


def tools():
    """True when the script would find its tools, asked the way it asks."""
    if not SH:
        return False
    if not os.path.exists(SCRIPT):
        return True  # let the tests fail on the missing script instead of skipping
    result = subprocess.run([SH, SCRIPT, "--check-tools"], capture_output=True, text=True, env=ENV)
    return result.returncode == 0


KUSTOMIZATION = """
    apiVersion: kustomize.config.k8s.io/v1beta1
    kind: Kustomization
    resources:
      - resourceset.yaml
"""

# A ResourceSet with inline inputs that renders one ConfigMap per input.
INLINE = """
    apiVersion: fluxcd.controlplane.io/v1
    kind: ResourceSet
    metadata:
      name: demo
      namespace: flux-system
    spec:
      inputs:
        - name: one
      resources:
        - apiVersion: v1
          kind: ConfigMap
          metadata:
            name: << inputs.name >>
            namespace: flux-system
          data:
            host: ${HARBOR_HOST}
"""


@unittest.skipUnless(tools(), "needs sh, kubectl, flux envsubst, the Flux Operator CLI and flux-schema")
class ValidateRendered(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="\n") as f:
            f.write(textwrap.dedent(text).lstrip())

    def run_script(self, *args):
        result = subprocess.run([SH, SCRIPT, "--root", self.root.replace(os.sep, "/"), *args],
                                capture_output=True, text=True, env=ENV)
        return result.returncode, (result.stdout + result.stderr).splitlines()

    def test_clean_cluster_passes(self):
        self.write("clusters/demo/kustomization.yaml", KUSTOMIZATION)
        self.write("clusters/demo/resourceset.yaml", INLINE)

        code, lines = self.run_script()

        self.assertEqual(lines, ["clusters/demo: 1 roots, 1 ResourceSets and 0 generated Kustomizations render to 2 valid objects."])
        self.assertEqual(code, 0)

    def test_inputs_from_come_from_the_generator_folders(self):
        self.write("clusters/demo/kustomization.yaml", """
            apiVersion: kustomize.config.k8s.io/v1beta1
            kind: Kustomization
            resources:
              - generator.yaml
              - provider.yaml
              - resourceset.yaml
        """)
        self.write("clusters/demo/generator.yaml", """
            apiVersion: source.extensions.fluxcd.io/v1beta1
            kind: ArtifactGenerator
            metadata:
              name: apps
              namespace: flux-system
            spec:
              sources:
                - alias: repo
                  kind: GitRepository
                  name: flux-system
              commonMetadata:
                labels:
                  app.kubernetes.io/part-of: apps
              pathPattern: "@repo/apps/{app}/app"
              artifacts:
                - name: "app-{app}"
                  originRevision: "@repo"
                  copy:
                    - from: "@repo/apps/{app}/app/**"
                      to: "@artifact/"
        """)
        self.write("clusters/demo/provider.yaml", """
            apiVersion: fluxcd.controlplane.io/v1
            kind: ResourceSetInputProvider
            metadata:
              name: apps
              namespace: flux-system
            spec:
              type: ExternalArtifact
              selectors:
                - matchLabels:
                    app.kubernetes.io/part-of: apps
        """)
        self.write("clusters/demo/resourceset.yaml", """
            apiVersion: fluxcd.controlplane.io/v1
            kind: ResourceSet
            metadata:
              name: demo
              namespace: flux-system
            spec:
              inputsFrom:
                - kind: ResourceSetInputProvider
                  name: apps
              resources:
                - apiVersion: v1
                  kind: ConfigMap
                  metadata:
                    name: << inputs.app >>
                    namespace: << inputs.provider.namespace >>
                  data:
                    artifact: << inputs.name >>
                    partOf: << get inputs "app.kubernetes.io/part-of" >>
        """)
        for path in ("apps/alpha/app", "apps/beta/app", "apps/gamma/controllers"):
            self.write(f"{path}/kustomization.yaml", "resources: []\n")
        out = os.path.join(self.root, "out")

        code, lines = self.run_script("--out", out.replace(os.sep, "/"))

        self.assertEqual(lines, ["clusters/demo: 1 roots, 1 ResourceSets and 0 generated Kustomizations render to 5 valid objects."])
        self.assertEqual(code, 0)
        with open(os.path.join(out, "demo.yaml"), encoding="utf-8") as f:
            rendered = f.read()
        for app in ("alpha", "beta"):
            self.assertIn(textwrap.dedent(f"""\
                data:
                  artifact: app-{app}
                  partOf: apps
                kind: ConfigMap
                metadata:"""), rendered)
            self.assertRegex(rendered, rf"\n  name: {app}\n  namespace: flux-system\n")
        self.assertNotIn("gamma", rendered)

    def test_substitutes_the_clusters_own_settings(self):
        self.write("clusters/demo/kustomization.yaml", """
            apiVersion: kustomize.config.k8s.io/v1beta1
            kind: Kustomization
            resources:
              - settings.yaml
              - resourceset.yaml
        """)
        self.write("clusters/demo/settings.yaml", """
            apiVersion: v1
            kind: ConfigMap
            metadata:
              name: cluster-settings
              namespace: flux-system
            data:
              APPS_SUBDOMAIN: demo.apps
        """)
        self.write("clusters/demo/resourceset.yaml", INLINE.replace("${HARBOR_HOST}", "${APPS_SUBDOMAIN}"))
        # The other cluster has no such setting, so its render fails on the variable.
        self.write("clusters/other/kustomization.yaml", KUSTOMIZATION)
        self.write("clusters/other/resourceset.yaml", INLINE.replace("${HARBOR_HOST}", "${APPS_SUBDOMAIN}"))
        out = os.path.join(self.root, "out")

        code, lines = self.run_script("--out", out.replace(os.sep, "/"))

        self.assertEqual(lines[0], "clusters/demo: 1 roots, 1 ResourceSets and 0 generated Kustomizations render to 3 valid objects.")
        self.assertEqual(lines[1], "clusters/other: flux envsubst clusters/other failed:")
        self.assertRegex("\n".join(lines[2:]), r"APPS_SUBDOMAIN")
        self.assertEqual(code, 1)
        with open(os.path.join(out, "demo.yaml"), encoding="utf-8") as f:
            self.assertIn("host: demo.apps\n", f.read())

    def test_follows_flux_kustomizations_on_the_repo(self):
        self.write("clusters/demo/kustomization.yaml", """
            apiVersion: kustomize.config.k8s.io/v1beta1
            kind: Kustomization
            resources:
              - shared.yaml
              - elsewhere.yaml
        """)
        self.write("clusters/demo/shared.yaml", """
            apiVersion: kustomize.toolkit.fluxcd.io/v1
            kind: Kustomization
            metadata:
              name: shared
              namespace: flux-system
            spec:
              interval: 10m
              prune: true
              sourceRef:
                kind: GitRepository
                name: flux-system
              path: ./shared/demo/
        """)
        # Another repository's path is not this repo's to render.
        self.write("clusters/demo/elsewhere.yaml", """
            apiVersion: kustomize.toolkit.fluxcd.io/v1
            kind: Kustomization
            metadata:
              name: elsewhere
              namespace: flux-system
            spec:
              interval: 10m
              prune: true
              sourceRef:
                kind: GitRepository
                name: other
              path: ./missing
        """)
        self.write("shared/demo/kustomization.yaml", KUSTOMIZATION)
        self.write("shared/demo/resourceset.yaml", INLINE)

        code, lines = self.run_script()

        self.assertEqual(lines, ["clusters/demo: 2 roots, 1 ResourceSets and 0 generated Kustomizations render to 4 valid objects."])
        self.assertEqual(code, 0)

    def test_sops_secrets_and_allowed_kinds_skip_other_missing_schemas_fail(self):
        self.write("clusters/demo/kustomization.yaml", """
            apiVersion: kustomize.config.k8s.io/v1beta1
            kind: Kustomization
            resources:
              - secret.yaml
              - policy.yaml
              - typo.yaml
        """)
        self.write("clusters/demo/secret.yaml", """
            apiVersion: v1
            kind: Secret
            metadata:
              name: demo
              namespace: flux-system
            stringData:
              token: ENC[AES256_GCM,data:AAAA,type:str]
            sops:
              version: 3.13.3
        """)
        self.write("clusters/demo/policy.yaml", """
            apiVersion: security.istio.io/v1
            kind: AuthorizationPolicy
            metadata:
              name: allow-nothing
              namespace: flux-system
            spec: {}
        """)
        self.write("clusters/demo/typo.yaml", """
            apiVersion: kustomize.toolkit.fluxcd.io/v2
            kind: Kustomization
            metadata:
              name: typo
              namespace: flux-system
            spec:
              interval: 10m
              prune: true
              sourceRef:
                kind: GitRepository
                name: other
        """)

        code, lines = self.run_script()

        self.assertEqual(lines[0], "clusters/demo: the rendered objects do not match their schemas:")
        report = "\n".join(lines[1:])
        self.assertRegex(report, r"kustomize\.toolkit\.fluxcd\.io/v2/Kustomization/flux-system/typo is invalid")
        self.assertNotIn("Secret", report)
        self.assertNotIn("AuthorizationPolicy", report)
        self.assertEqual(code, 1)

    def write_component_cluster(self):
        """A cluster whose ResourceSet makes a <component>-configs Kustomization on the
        component's ExternalArtifact, as shared/resourcesets/configs.yaml does."""
        self.write("clusters/demo/kustomization.yaml", """
            apiVersion: kustomize.config.k8s.io/v1beta1
            kind: Kustomization
            resources:
              - generator.yaml
              - provider.yaml
              - resourceset.yaml
        """)
        self.write("clusters/demo/generator.yaml", """
            apiVersion: source.extensions.fluxcd.io/v1beta1
            kind: ArtifactGenerator
            metadata:
              name: components
              namespace: flux-system
            spec:
              sources:
                - alias: repo
                  kind: GitRepository
                  name: flux-system
              commonMetadata:
                labels:
                  app.kubernetes.io/part-of: components
              pathPattern: "@repo/apps/{component}/controllers"
              artifacts:
                - name: "component-{component}"
                  originRevision: "@repo"
                  copy:
                    - from: "@repo/apps/{component}/controllers/**"
                      to: "@artifact/controllers/"
                    - from: "@repo/apps/{component}/configs/**"
                      to: "@artifact/configs/"
        """)
        self.write("clusters/demo/provider.yaml", """
            apiVersion: fluxcd.controlplane.io/v1
            kind: ResourceSetInputProvider
            metadata:
              name: components
              namespace: flux-system
            spec:
              type: ExternalArtifact
              selectors:
                - matchLabels:
                    app.kubernetes.io/part-of: components
        """)
        self.write("clusters/demo/resourceset.yaml", """
            apiVersion: fluxcd.controlplane.io/v1
            kind: ResourceSet
            metadata:
              name: component-configs
              namespace: flux-system
            spec:
              inputsFrom:
                - kind: ResourceSetInputProvider
                  name: components
              resources:
                - apiVersion: kustomize.toolkit.fluxcd.io/v1
                  kind: Kustomization
                  metadata:
                    name: << inputs.component >>-configs
                    namespace: flux-system
                  spec:
                    interval: 1h
                    prune: true
                    sourceRef:
                      kind: ExternalArtifact
                      name: << inputs.name >>
                    path: ./configs
                    postBuild:
                      substituteFrom:
                        - kind: ConfigMap
                          name: flux-runtime-info
                    patches:
                      - target:
                          kind: ConfigMap
                        patch: |
                          apiVersion: v1
                          kind: ConfigMap
                          metadata:
                            name: _
                            labels:
                              patched: "yes"
        """)
        self.write("apps/demo/controllers/kustomization.yaml", "resources: []\n")
        self.write("apps/demo/configs/kustomization.yaml", KUSTOMIZATION.replace(
            "resourceset.yaml", "configmap.yaml"))
        self.write("apps/demo/configs/configmap.yaml", """
            apiVersion: v1
            kind: ConfigMap
            metadata:
              name: settings
              namespace: demo
            data:
              host: ${HARBOR_HOST}
        """)

    def write_exported_inputs(self):
        """Make write_component_cluster's generator export inputs.yaml, with a default, and its
        ResourceSet use it, as shared/resourcesets/generators/components.yaml does."""
        self.write_component_cluster()
        for path, old, new in (
                ("clusters/demo/generator.yaml", "      copy:\n", """\
      inputsFrom: "@artifact/inputs.yaml"
      copy:
        - from: "@repo/apps/inputs.yaml"
          to: "@artifact/inputs.yaml"
        - from: "@repo/apps/{component}/inputs.yaml"
          to: "@artifact/inputs.yaml"
          optional: true
"""),
                ("clusters/demo/resourceset.yaml", "        interval: 1h\n", """\
        dependsOn: << prepend inputs.configsDependsOn (dict "name" inputs.component) | toYaml | nindent 10 >>
        interval: 1h
""")):
            with open(os.path.join(self.root, path), encoding="utf-8") as f:
                text = f.read()
            self.assertEqual(text.count(old), 1)
            self.write(path, text.replace(old, new))
        self.write("apps/inputs.yaml", "# The default.\nconfigsDependsOn: []\n")
        self.write("apps/other/controllers/kustomization.yaml", "resources: []\n")
        self.write("apps/other/configs/kustomization.yaml", "resources: []\n")
        self.write("apps/other/inputs.yaml", "---\n# Why.\nconfigsDependsOn:\n  # CRDs\n  - name: demo\n")

    def test_exported_inputs_come_from_the_folder_or_the_default(self):
        self.write_exported_inputs()
        out = os.path.join(self.root, "out")

        code, lines = self.run_script("--out", out.replace(os.sep, "/"))

        self.assertEqual(code, 0, lines)
        with open(os.path.join(out, "demo.yaml"), encoding="utf-8") as f:
            rendered = f.read()
        self.assertIn("  dependsOn:\n  - name: demo\n  interval: 1h\n", rendered)
        self.assertIn("  dependsOn:\n  - name: other\n  - name: demo\n  interval: 1h\n", rendered)

    def test_missing_default_inputs_fail(self):
        self.write_exported_inputs()
        os.remove(os.path.join(self.root, "apps/inputs.yaml"))

        code, lines = self.run_script()

        self.assertEqual(lines, ["clusters/demo: ResourceSet flux-system/component-configs: ArtifactGenerator "
                                 "copies apps/inputs.yaml, which does not exist, to @artifact/inputs.yaml"])
        self.assertEqual(code, 1)

    def test_renders_the_folders_generated_kustomizations_apply(self):
        self.write_component_cluster()
        out = os.path.join(self.root, "out")

        code, lines = self.run_script("--out", out.replace(os.sep, "/"))

        self.assertEqual(lines, ["clusters/demo: 1 roots, 1 ResourceSets and 1 generated "
                                 "Kustomizations render to 5 valid objects."])
        self.assertEqual(code, 0)
        with open(os.path.join(out, "demo.yaml"), encoding="utf-8") as f:
            rendered = f.read()
        # Built as the Kustomization builds it: its patches, its labels, its substitution.
        self.assertIn("host: harbor.example.internal\n", rendered)
        self.assertIn("patched: \"yes\"", rendered)
        self.assertIn("kustomize.toolkit.fluxcd.io/name: demo-configs", rendered)
        # flux build rewrites the kustomization.yaml it builds; the repo's stays as written.
        with open(os.path.join(self.root, "apps/demo/configs/kustomization.yaml"), encoding="utf-8") as f:
            self.assertEqual(f.read(), textwrap.dedent(KUSTOMIZATION.replace(
                "resourceset.yaml", "configmap.yaml")).lstrip())

    def test_typo_in_a_generated_kustomizations_folder_fails(self):
        self.write_component_cluster()
        self.write("apps/demo/configs/configmap.yaml", """
            apiVersion: v1
            kind: ConfigMap
            metadata:
              name: settings
              namespace: demo
            dataa:
              host: ${HARBOR_HOST}
        """)

        code, lines = self.run_script()

        self.assertEqual(lines[0], "clusters/demo: the rendered objects do not match their schemas:")
        self.assertRegex("\n".join(lines[1:]), r"v1/ConfigMap/demo/settings is invalid")
        self.assertEqual(code, 1)

    def test_unknown_variable_in_a_generated_kustomizations_folder_fails(self):
        self.write_component_cluster()
        self.write("apps/demo/configs/configmap.yaml", """
            apiVersion: v1
            kind: ConfigMap
            metadata:
              name: settings
              namespace: demo
            data:
              host: ${NO_SUCH_SETTING}
        """)

        code, lines = self.run_script()

        self.assertEqual(lines[0], "clusters/demo: Kustomization flux-system/demo-configs "
                                   "(apps/demo/configs) does not build:")
        self.assertRegex("\n".join(lines[1:]), r"NO_SUCH_SETTING")
        self.assertEqual(code, 1)

    def test_template_typo_fails_on_the_rendered_object(self):
        self.write("clusters/demo/kustomization.yaml", KUSTOMIZATION)
        self.write("clusters/demo/resourceset.yaml", INLINE.replace("""
          data:
            host: ${HARBOR_HOST}""", """
          dataa:
            host: ${HARBOR_HOST}"""))

        code, lines = self.run_script()

        self.assertEqual(lines[0], "clusters/demo: the rendered objects do not match their schemas:")
        self.assertRegex("\n".join(lines[1:]), r"v1/ConfigMap/flux-system/one is invalid")
        self.assertEqual(code, 1)


REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def block(text, opener):
    """The lines after the line starting with opener, up to its closing line at the same indent."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip().startswith(opener))
    indent = len(lines[start]) - len(lines[start].lstrip())
    body = []
    for line in lines[start + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        body.append(line)
    return body


class RuntimeInfoPlaceholders(unittest.TestCase):
    """validate-rendered fakes flux-runtime-info, which bootstrap writes; the two lists of
    keys must match. Needs no Flux tools, so it runs wherever the script tests run."""

    def test_placeholders_match_the_keys_bootstrap_writes(self):
        with open(os.path.join(REPO, "bootstrap", "vks", "main.tf"), encoding="utf-8") as f:
            terraform = block(f.read(), "runtime_info = {")
        written = set()
        for line in block("\n".join(terraform), "data = merge("):
            key = line.strip().split("=", 1)[0].strip()
            if "=" in line and key.isidentifier() and key.isupper():
                written.add(key)
        with open(SCRIPT, encoding="utf-8") as f:
            shell = block(f.read(), "runtime_info() {")
        faked = {line.strip().split("=", 1)[0] for line in shell
                 if "=" in line and line.strip().split("=", 1)[0].isidentifier()
                 and line.strip().split("=", 1)[0].isupper()}

        self.assertTrue(written, "no runtime_info data keys found in bootstrap/vks/main.tf")
        self.assertEqual(faked, written)


if __name__ == "__main__":
    unittest.main()
