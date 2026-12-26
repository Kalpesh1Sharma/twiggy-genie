"""Local release checks. Never echo matched text or unexpected filenames."""

import argparse
import ast
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from urllib.parse import unquote
from zipfile import ZipFile

SECRET = re.compile(r"""(?ix)
    (?:gsk_|AIza|ghp_|github_pat_|sk-proj-)[a-z0-9_-]{18,}
    |Bearer\s+[a-z0-9._~-]{24,}
    |-----BEGIN\s+(?:RSA\s+|EC\s+)?PRIVATE\s+KEY
    |[#?&](?:group|access_token|token)=[\w.-]{16,}
    |(?:api_key|password|confirmation_id|token|secret|nonce)["']?\s*[:=]\s*["']?[\w-]{24,}
""")
LOCAL = re.compile(r"(?i)(?:\b[A-Z]:[\\/](?![\\/])|/(?:users|home)/[\w.-]+/|file:/{3})")


def require(ok, category):
    if not ok:
        raise SystemExit("Preflight failure: " + category)


def anchors(text):
    return {
        re.sub(r"[^\w -]", "", s.lower()).strip().replace(" ", "-")
        for s in re.findall(r"^#+\s+(.+)$", text, re.M)
    }


def verify(files):
    from release import MANIFEST, MODULES, PUBLIC, REVIEW, SCREENS, TESTS

    require(MANIFEST in files, "no manifest")
    manifest = json.loads(files[MANIFEST])
    require(
        manifest["package"] in ("Phase5C-Review", "Phase5C-Release"), "package name"
    )
    review = manifest["package"] == "Phase5C-Review"
    required = set(PUBLIC) | {MANIFEST, "release-inputs.json"}
    required.update("genie/" + s + ".py" for s in MODULES)
    required.update("test_" + s + ".py" for s in TESTS)
    required.update("phase5b-browser-verified/" + s + ".png" for s in SCREENS)
    if review:
        required.update(REVIEW)
        require(required <= files.keys(), "missing review file")
        for s in json.loads(files["phase5c/final/browser/browser.json"])["captures"]:
            require(re.fullmatch("[a-z0-9-]+", s), "screenshot path")
            required.add("phase5c/final/browser/" + s + ".png")
    require(required <= files.keys(), "missing release file")
    frozen = json.loads(files["release-inputs.json"])
    require(
        {n for n in frozen if n.startswith("data/")}
        == {
            "data/" + s
            for s in "dishes.csv dishes.json intents.json restaurants.csv restaurants.json README.md".split()
        },
        "original dataset",
    )
    require(len([n for n in frozen if n.startswith("static/")]) == 74, "asset count")
    require(
        {n for n in frozen if not n.startswith(("static/", "data/"))}
        == set(
            "challenge-v1.json dialogue_challenge.py mcp_challenge.py evaluate.py sample-spec.json phase2.json adversarial.json".split()
        ),
        "evaluation inputs",
    )
    require(
        all(
            re.fullmatch(r"static/(?:assets/)?[a-z0-9-]+\.(?:css|js|json|svg|webp)", n)
            for n in frozen
            if n.startswith("static/")
        ),
        "static paths",
    )
    required.update(n for n in frozen if review or not n.startswith("data/"))
    if not review:
        required.add("data/.gitkeep")
        require(files.get("data/.gitkeep") == b"", "empty stub")
    require(
        all(re.fullmatch("[a-f0-9]{64}", v) for v in frozen.values()), "frozen digests"
    )
    require(set(files) == required, "unexpected or missing file")
    require(set(manifest["sha256"]) == required - {MANIFEST}, "manifest paths")
    links = 0
    for name, data in files.items():
        p = PurePosixPath(name)
        require(
            not p.is_absolute()
            and ".." not in p.parts
            and "\\" not in name
            and ":" not in name
            and p.as_posix() == name,
            "path",
        )
        require(
            not re.search(
                r"(?i)(?:^|/)(?:__pycache__|\.venv|\.git(?:/|$)|\.cache|\.aws|node_modules|\.env(?!(?:\.railway)?\.example$))|\.(?:db|sqlite\d*|zip|key|pem|log|pyc|bak)(?:$|[-.])",
                name,
            ),
            "sensitive file",
        )
        if name != MANIFEST:
            h = hashlib.sha256(data).hexdigest()
            require(
                h == manifest["sha256"][name] and h == frozen.get(name, h),
                "file integrity",
            )
        if p.suffix in (".webp", ".png", ".webm"):
            require(
                data.startswith(
                    {".webp": b"RIFF", ".png": b"\x89PNG", ".webm": b"\x1aE\xdf\xa3"}[
                        p.suffix
                    ]
                ),
                "media signature",
            )
            continue
        text = data.decode("utf8")
        require(not SECRET.search(text), "potential credential")
        require(not LOCAL.search(text), "local path")
        if p.suffix == ".py":
            ast.parse(text)
        if p.suffix == ".md":
            for url in re.findall(
                r"\]\(([^)\s]+)\)|<(?:img|a)\s+[^>]*?(?:src|href)=\"([^\"]+)\"", text
            ):
                rel = unquote(url[0] or url[1])
                if rel.startswith(("https://", "http://")):
                    continue
                target, _, fragment = rel.partition("#")
                target = (p.parent / target).as_posix() if target else name
                require(target in files, "broken relative link in " + name)
                if fragment:
                    require(
                        fragment in anchors(files[target].decode("utf8")),
                        "heading link in " + name,
                    )
                links += 1
    fields = next(
        s
        for s in ast.parse(files["genie/config.py"]).body
        if isinstance(s, ast.ClassDef) and s.name == "Settings"
    )
    sample = files[".env.example"].decode().replace("\r\n", "\n")
    for field in fields.body:
        if isinstance(field, ast.AnnAssign):
            key = "GENIE_" + field.target.id.upper()
            if isinstance(field.value, ast.Call):
                key = next(
                    (
                        kw.value.value
                        for kw in field.value.keywords
                        if kw.arg == "validation_alias"
                    ),
                    key,
                )
            require(
                re.search(r"^(?:# )?" + key + "=", sample, re.M),
                "missing environment variable",
            )
    for key in ("GROQ_API_KEY", "GEMINI_API_KEY"):
        require(re.search("^" + key + "=$", sample, re.M), "nonempty credential")
    cloud = files[".env.railway.example"].decode().replace("\r", "")
    for line in (
        "GROQ_API_KEY=",
        "GEMINI_API_KEY=",
        "GENIE_CLOUD_ENABLED=false",
        "GENIE_PRODUCTION=true",
        "GENIE_DEBUG=false",
        "DB=/state/twiggy.db",
        "TRUSTED_PROXIES=",
    ):
        require(line in cloud.splitlines(), "unsafe template")
    mapping = json.loads(files["static/assets/dish-art.json"])
    require(
        set(mapping)
        == (
            {d["id"] for d in json.loads(files["data/dishes.json"])}
            if review
            else {f"D{i:04}" for i in range(1, 3001)}
        )
        and len(mapping) == 3000
        and len(set(mapping.values())) == 46
        and all("static/assets/" + v in files for v in mapping.values()),
        "catalogue mapping",
    )
    print(
        "PASS",
        manifest["package"],
        len(files),
        "files",
        links,
        "links, hashes, paths, credential patterns, configuration and artwork",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("candidate", type=Path)
    path = parser.parse_args().candidate
    if path.is_dir():
        paths = list(path.rglob("*"))
        require(not any(f.is_symlink() for f in paths), "symbolic link")
        verify(
            {
                f.relative_to(path).as_posix(): f.read_bytes()
                for f in paths
                if f.is_file()
            }
        )
    else:
        with ZipFile(path) as z:
            require(len(z.namelist()) == len(set(z.namelist())), "duplicate entries")
            verify({n: z.read(n) for n in z.namelist()})
