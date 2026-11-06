"""Check a package folder installed for Windows is complete, since macOS can't run it.

Every requirement that applies on Windows must be present, and native files must be Windows ones.
"""
import sys
from importlib.metadata import distributions
from pathlib import Path

from packaging.requirements import Requirement

WINDOWS = {"sys_platform": "win32", "platform_system": "Windows", "os_name": "nt", "platform_machine": "AMD64",
           "python_version": "3.14", "python_full_version": "3.14.3", "implementation_name": "cpython",
           "platform_python_implementation": "CPython"}
folder = Path(sys.argv[1])
key = lambda name: name.lower().replace("_", "-").replace(".", "-")
dists = list(distributions(path=[str(folder)]))
have = {key(d.metadata["Name"]) for d in dists}

problems = []
for d in dists:
    for text in d.requires or []:
        req = Requirement(text)
        applies = req.marker is None or req.marker.evaluate({**WINDOWS, "extra": ""})
        if applies and key(req.name) not in have:
            problems.append(f"{d.metadata['Name']} needs {req.name}")
problems += [f"not a Windows file: {p}" for p in folder.rglob("*") if p.suffix in (".so", ".dylib")]
pyds = [p for p in folder.rglob("*.pyd")]
problems += [f"wrong Python version: {p}" for p in pyds if "cp3" in p.name and "cp314" not in p.name and "abi3" not in p.name]
dot_pth = list(folder.glob("*.pth"))    # the embedded Python doesn't read these
problems += [f"needs .pth support: {p.name}" for p in dot_pth if "import " in p.read_text("utf-8", "ignore")]

print(f"{len(dists)} packages, {len(pyds)} Windows modules")
if problems:
    sys.exit("\n".join(problems))
