"""Download the open-source front-end libraries (Monaco editor, marked,
DOMPurify, KaTeX) from the npm registry into web/vendor on first start, so
classrooms work without internet access afterwards."""

import io
import os
import shutil
import tarfile
import urllib.request

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR_DIR = os.path.join(APP_DIR, "web", "vendor")

PACKAGES = [
    # (name, version, [(path inside package, destination under vendor/<name>)])
    ("monaco-editor", "0.52.2", [("package/min/vs/", "min/vs/"), ("package/LICENSE", "LICENSE")]),
    ("marked", "15.0.12", [("package/marked.min.js", "marked.min.js"), ("package/LICENSE.md", "LICENSE.md")]),
    ("dompurify", "3.2.6", [("package/dist/purify.min.js", "purify.min.js"), ("package/LICENSE", "LICENSE")]),
    ("katex", "0.16.22", [("package/dist/katex.min.js", "katex.min.js"), ("package/dist/katex.min.css", "katex.min.css"),
                          ("package/dist/fonts/", "fonts/"),
                          ("package/dist/contrib/auto-render.min.js", "auto-render.min.js"),
                          ("package/LICENSE", "LICENSE")]),
]

MARKER = ".version"


def _installed(name, version):
    m = os.path.join(VENDOR_DIR, name, MARKER)
    return os.path.exists(m) and open(m).read().strip() == version


def missing():
    return [p for p in PACKAGES if not _installed(p[0], p[1])]


def install(log=print):
    todo = missing()
    for name, version, mapping in todo:
        url = "https://registry.npmjs.org/%s/-/%s-%s.tgz" % (name, name, version)
        log("  downloading %s %s ..." % (name, version))
        with urllib.request.urlopen(url, timeout=120) as r:
            data = r.read()
        dest_root = os.path.join(VENDOR_DIR, name)
        tmp_root = dest_root + ".tmp"
        shutil.rmtree(tmp_root, ignore_errors=True)
        os.makedirs(tmp_root)
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            for member in tar.getmembers():
                if not member.isfile():
                    continue
                for src, dst in mapping:
                    if member.name == src or (src.endswith("/") and member.name.startswith(src)):
                        rel = dst + member.name[len(src):] if src.endswith("/") else dst
                        rel = os.path.normpath(rel)
                        if rel.startswith("..") or os.path.isabs(rel):
                            continue
                        out = os.path.join(tmp_root, rel)
                        os.makedirs(os.path.dirname(out), exist_ok=True)
                        with tar.extractfile(member) as fsrc, open(out, "wb") as fdst:
                            shutil.copyfileobj(fsrc, fdst)
        with open(os.path.join(tmp_root, MARKER), "w") as f:
            f.write(version)
        shutil.rmtree(dest_root, ignore_errors=True)
        os.rename(tmp_root, dest_root)
    return len(todo)


if __name__ == "__main__":
    n = install()
    print("vendor libraries ready (%d downloaded)" % n)
