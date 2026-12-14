"""Build the Android companion APK and stage it for the house to serve.

Does not run from the Settings UI. Arelis will not shell out to Gradle.
You run this when you want a new APK on the phone.

Release signing uses ARELIS_ANDROID_KEYSTORE* in the environment. Without
those this produces a debug APK, which will update a phone that already
has a debug build from the same machine and will not update a release
install. Never commit a keystore — the repo is public.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / "android" / "arelis-notify"
STAGED = ROOT / "companion"


def _gradle() -> list[str]:
    if os.name == "nt":
        wrapper = ANDROID / "gradlew.bat"
        if wrapper.is_file() and (ANDROID / "gradle" / "wrapper" / "gradle-wrapper.jar").is_file():
            return [str(wrapper)]
    else:
        wrapper = ANDROID / "gradlew"
        if wrapper.is_file() and (ANDROID / "gradle" / "wrapper" / "gradle-wrapper.jar").is_file():
            return [str(wrapper)]
    return ["gradle"]


def _java_major(java_home: Path) -> int:
    """Best-effort major version from JAVA_HOME `release` metadata or `java -version`."""
    rel = java_home / "release"
    if rel.is_file():
        m = re.search(r'JAVA_VERSION="(\d+)', rel.read_text(encoding="utf-8", errors="ignore"))
        if m:
            return int(m.group(1))
    exe = java_home / "bin" / ("java.exe" if os.name == "nt" else "java")
    if exe.is_file():
        res = subprocess.run([str(exe), "-version"], capture_output=True, text=True)
        out = (res.stderr or "") + "\n" + (res.stdout or "")
        m = re.search(r'version "(\d+)', out)
        if m:
            return int(m.group(1))
    return 0


def _gradle_env() -> dict[str, str]:
    """Ensure JAVA_HOME uses JDK 17-21 (Gradle 8.7 fails on JDK 25+) and ANDROID_HOME is set."""
    env = dict(os.environ)
    cur = env.get("JAVA_HOME", "").strip()
    cur_major = _java_major(Path(cur)) if cur and Path(cur).is_dir() else 0
    if not (17 <= cur_major <= 21):
        home = Path.home()
        candidates: list[Path] = []
        jdks = home / ".jdks"
        if jdks.is_dir():
            for pat in ("jbr-21*", "*21*", "*17*"):
                candidates.extend(sorted(jdks.glob(pat)))
        for base in (Path("C:/Program Files/Eclipse Adoptium"), Path("C:/Program Files/Microsoft"), Path("C:/Program Files/Java")):
            if base.is_dir():
                for pat in ("*21*", "*17*"):
                    candidates.extend(sorted(base.glob(pat)))
        for cand in candidates:
            major = _java_major(cand)
            if 17 <= major <= 21:
                env["JAVA_HOME"] = str(cand)
                env["PATH"] = f"{cand / 'bin'}{os.pathsep}{env.get('PATH', '')}"
                break
    if not env.get("ANDROID_HOME") and not env.get("ANDROID_SDK_ROOT"):
        local_props = ANDROID / "local.properties"
        sdk = ""
        if local_props.is_file():
            for line in local_props.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.strip().startswith("sdk.dir="):
                    sdk = line.split("=", 1)[1].strip().replace("\\:", ":")
                    break
        if not sdk and os.name == "nt":
            guess = Path(env.get("LOCALAPPDATA", "")) / "Android" / "Sdk"
            if guess.is_dir():
                sdk = str(guess)
        if sdk:
            env["ANDROID_HOME"] = sdk
    return env


def main() -> int:
    sys.path.insert(0, str(ROOT))
    from arelis.companion_pack import (
        ApkOffer,
        env_keystore_configured,
        file_sha256,
        parse_gradle_version,
        sidecar_path,
        write_sidecar,
    )

    gradle = ANDROID / "app" / "build.gradle.kts"
    expected = parse_gradle_version(gradle.read_text(encoding="utf-8"))
    if expected is None:
        print("Could not read versionCode from android/arelis-notify/app/build.gradle.kts", file=sys.stderr)
        return 2
    signed = env_keystore_configured()
    task = ":app:assembleRelease" if signed else ":app:assembleDebug"
    kind = "release" if signed else "debug"
    print(f"Building companion {expected.version_name} ({kind})…")
    cmd = [*_gradle(), task]
    result = subprocess.run(cmd, cwd=str(ANDROID), env=_gradle_env())
    if result.returncode != 0:
        return result.returncode
    built = (
        ANDROID
        / "app"
        / "build"
        / "outputs"
        / "apk"
        / kind
        / f"app-{kind}.apk"
    )
    if not built.is_file():
        print(f"Gradle finished but {built} is missing.", file=sys.stderr)
        return 2
    STAGED.mkdir(parents=True, exist_ok=True)
    dest = STAGED / "arelis.apk"
    shutil.copy2(built, dest)
    for stale in (sidecar_path(dest), dest.with_name(dest.name + ".json")):
        if stale.exists():
            stale.unlink()
    offer = ApkOffer(
        path=dest,
        version_code=expected.version_code,
        version_name=expected.version_name,
        sha256=file_sha256(dest),
        size=dest.stat().st_size,
        signed=kind,
        source=str(dest),
    )
    write_sidecar(dest, offer)
    print(f"Staged {dest}")
    print(f"  version {offer.version_name} ({offer.version_code})")
    print(f"  {offer.size} bytes")
    print(f"  sha256 {offer.sha256}")
    print("  signed", offer.signed)
    print("Settings → Notify will now grow a download QR once Arelis is running.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
