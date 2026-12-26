"""Publish only the exact set of digests accepted by the full CAD job."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

env = os.environ
LABEL = "io.yjbeetle.dockersw.acceptance"


def run(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def digest(image):
    value = json.loads(run("docker", "buildx", "imagetools", "inspect", image,
                           "--format", "{{json .Manifest}}"))["digest"]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise ValueError(f"Invalid registry digest for {image}")
    return value


def acceptance():
    languages = [row.split("\t")[0] for row in Path(env["SW_LANGUAGE_PLAN"]).read_text().splitlines()]
    inputs = {key: env[key] for key in ("SW_MEDIA_PATH", "SW_ASSETS_PATH", "SW_FONTS_PATH",
                                        "SW_CUSTOM_FONTS_PATH", "SW_FONT_REVISION")}
    identity = hashlib.sha256(json.dumps([inputs, languages], sort_keys=True).encode()).hexdigest()
    receipt = f"{env['SW_RUNTIME_REPO']}:verified-{env['GITHUB_SHA']}-{identity[:24]}"
    images = {}
    for kind in ("RUNTIME", "PREINSTALLED", "EXECUTABLE"):
        repo = env[f"SW_{kind}_REPO"]
        suffixes = [""] if kind == "RUNTIME" else ["", *("-" + lang for lang in languages)]
        for suffix in suffixes:
            for variant in ("", "-cli"):
                tag = f"{repo}:{env['SW_IMAGE_SHA_TAG']}{suffix}{variant}"
                images[tag] = digest(tag)
    return receipt, dict(commit=env["GITHUB_SHA"], suite="full", languages=languages,
                         inputs=identity, images=images, payload=digest(env["SW_RUNTIME_PAYLOAD_IMAGE"]))


def promote(record):
    branch = env["GITHUB_REF_NAME"]
    head = run("git", "ls-remote", "--exit-code", "origin", f"refs/heads/{branch}").split()[0]
    if head != record["commit"]:
        sys.exit("Branch advanced. Refusing to update release tags.")
    alias = "latest" if branch == "main" else branch
    for image, expected in record["images"].items():
        repo, tag = image.rsplit(":", 1)
        target = f"{repo}:{alias}{tag.removeprefix(env['SW_IMAGE_SHA_TAG'])}"
        run("docker", "buildx", "imagetools", "create", "--prefer-index=false",
            "--tag", target, f"{repo}@{expected}")
        if digest(target) != expected:
            sys.exit(f"Published digest mismatch for {target}")
        print(f"Verified {target} @ {expected}", flush=True)


def main(mode):
    if env["SW_PROMOTE_IMAGES"] != "true" or env["SWCLI_RUNTIME_SUITE"] != "full":
        sys.exit("Only a full release run can promote images")
    if mode == "reuse":
        try:
            receipt, record = acceptance()
            run("docker", "pull", "--quiet", receipt)
            labels = json.loads(run("docker", "image", "inspect", receipt, "--format", "{{json .Config.Labels}}"))
            if json.loads(labels[LABEL]) != record:
                return False
        except (subprocess.CalledProcessError, KeyError, ValueError, TypeError):
            return False
    elif mode == "record":
        receipt, record = acceptance()
        # A scratch image stores only metadata. No Drive paths or credentials.
        run("docker", "buildx", "build", "--push", "--provenance=false", "--label",
            LABEL + "=" + json.dumps(record, separators=(",", ":")), "-t", receipt, "-",
            input="FROM scratch\nCMD [\"/receipt-only\"]\n")
    else:
        raise ValueError(mode)
    promote(record)
    return True


if __name__ == "__main__":
    reused = main(sys.argv[1])
    if sys.argv[1] == "reuse":
        with open(env["GITHUB_OUTPUT"], "a") as output:
            print(f"already_verified={str(reused).lower()}", file=output)
