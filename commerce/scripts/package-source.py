"""导出可分享源码包；显式限定文件，不打包本地凭证、日志、数据库和依赖。"""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parents[1]
output = root.parent / "globex-java-commerce-source.zip"
files = [root / name for name in ("README.md", "WALKTHROUGH.md", "pom.xml", "compose.yml", "build-settings.xml", ".gitignore")]
for directory in ("src", "scripts", "integrations", "deploy", "verification"):
    files.extend(p for p in (root / directory).rglob("*") if p.is_file() and "__pycache__" not in p.parts)
with ZipFile(output, "w", ZIP_DEFLATED) as archive:
    for path in sorted(files):
        archive.write(path, "globex-java-commerce/" + path.relative_to(root).as_posix())
print(f"Source archive created: {output.name}, {len(files)} files")
