"""Build local, allowlisted, reproducible ZIPs. No copying of environment files or working trees."""

import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from preflight import verify

MANIFEST = "REVIEW-MANIFEST.json"
PUBLIC = """railway.json .env.railway.example setup_catalogue.py verify_deployment.py deployment_browser.py 
phase5c-results.json ci_checks.py resource_probe.py live_summary.py MCP-CLIENT.md RAILWAY.md SUBMISSION-CHECKLIST.md
app.py agent.py commerce.py planner.py index.html browser_smoke.py
evaluate.py diagnose_provider.py feasibility.py mcp_challenge.py dialogue_challenge.py run_challenge.py
check_runtime.py verify_phase3.py docker_check.py reliability.py preflight.py release.py
release-inputs.json results.json phase5b-matrix.json phase5b-concurrency.json phase5b-mcp.json
phase5b-runtime.json verification.json
README.md ARCHITECTURE.md EVALUATION.md DEPLOYMENT.md WALKTHROUGH.md
.gitattributes .gitignore .env.example .dockerignore .github/workflows/test.yml Dockerfile compose.yaml
requirements.txt requirements-browser.txt requirements.lock start.ps1""".split()
MODULES = "__init__ actions authorization config diagnostics eval_router executor followup language maintenance memory operations providers ranking response schema serve server storage".split()
TESTS = "dialogue phase15_review phase161 phase2 phase3 phase4 planning remediation system phase5b provider_matrix phase5c".split()
REVIEW = ["PHASE5C_REPORT.md", "phase5c/final/browser/browser.json"] + [
    "phase5c/final/" + name + ".json"
    for name in "runtime browser-trial inspector-expiry sdk resources mcp dialogue matrix sample adversarial phase2".split()
]
SCREENS = "01-welcome-1440 02-chat-390 03-review-390 04-tracking-390".split()


def names(review=False):
    files = set(PUBLIC)
    files.update("genie/" + name + ".py" for name in MODULES)
    files.update("test_" + name + ".py" for name in TESTS)
    files.update("phase5b-browser-verified/" + name + ".png" for name in SCREENS)
    files.update(
        n
        for n in json.loads(Path("release-inputs.json").read_bytes())
        if review or not n.startswith("data/")
    )
    if review:
        files.update(REVIEW)
        report = json.loads(Path("phase5c/final/browser/browser.json").read_bytes())
        files.update(
            "phase5c/final/browser/" + label + ".png" for label in report["captures"]
        )
    return files


def build(review=False):
    files = {}
    for name in sorted(names(review)):
        path = Path(name)
        if (
            not path.is_file()
            or path.is_symlink()
            or not path.resolve().is_relative_to(Path.cwd())
            or path.as_posix() != name
            or ".." in path.parts
        ):
            raise SystemExit("Missing or misplaced release input")
        files[name] = path.read_bytes()
    if not review:
        files["data/.gitkeep"] = b""
    kind = "Phase5C-Review" if review else "Phase5C-Release"
    digest = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    files[MANIFEST] = json.dumps(
        dict(package=kind, sha256=digest), indent=2, sort_keys=True
    ).encode()
    verify(files)
    target = Path("Twiggy-" + kind + ".zip")
    with ZipFile(target, "x") as z:
        for name, data in files.items():
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=6)
    print(target, hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--review", action="store_true")
    build(parser.parse_args().review)
