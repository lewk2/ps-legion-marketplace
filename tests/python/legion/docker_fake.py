# The fake docker and devcontainer: they log each call and answer from files in FAKE_STATE.

from contextlib import suppress
import hashlib
import json
import os
import shutil
import sys
import tarfile
import time
from collections.abc import Callable
from pathlib import Path
from fake_log import append_json_line
from waiting import WaitTimeoutError, eventually

state = Path(os.environ["FAKE_STATE"])
name, *args = sys.argv[1:]


def value(flag: str) -> str:
    return args[args.index(flag) + 1]


def image_path(image_id: str) -> Path:
    return state / "images" / image_id.replace(":", "-")


def image_alias(reference: str) -> Path:
    return state / hashlib.sha256(reference.encode()).hexdigest()


def record_image(image: dict) -> None:
    image_path(image["Id"]).write_text(json.dumps(image), encoding="utf-8")


def find_image(reference: str) -> dict | None:
    alias = image_alias(reference)
    path = image_path(alias.read_text(encoding="utf-8") if alias.is_file() else reference)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def tag_image(image: dict, tag: str) -> None:
    tags = image.setdefault("RepoTags", [])
    if tag not in tags:
        tags.append(tag)
    record_image(image)
    image_alias(tag).write_text(image["Id"], encoding="utf-8")


def wait_for_release(marker: str) -> None:
    with suppress(WaitTimeoutError):
        eventually(lambda: not (state / marker).exists(), f"release of Docker marker {marker}", timeout=45)


def mount(text: str) -> dict:
    fields = dict(word.split("=", 1) for word in text.split(",") if "=" in word)
    return {"Type": fields["type"], "Source": fields["source"], "Destination": fields["target"], "RW": "readonly" not in text.split(","), "Propagation": "rprivate"}


def up() -> None:
    (state / "up-endpoint").write_text(os.environ["DOCKER_HOST"], encoding="utf-8")
    label, token = value("--id-label").split("=", 1)
    id = token * 2
    if (state / "hang-up").exists():
        (state / f"{id}.container").write_text(json.dumps({"Id": id, "Config": {"Labels": {label: token}}, "State": {"Running": True}}), encoding="utf-8")
        time.sleep(5)  # wait-ok: model a Docker command that hangs after creating its container
    config = json.loads(Path(value("--config")).read_text(encoding="utf-8"))
    assert "--pull=never" in config["runArgs"]
    labels = dict(args[index + 1].split("=", 1) for index, word in enumerate(args) if word == "--id-label")
    record = {
        "Id": id,
        "Image": config["image"],
        "Config": {"User": config["containerUser"], "Labels": labels},
        "HostConfig": {
            "CapDrop": ["ALL"],
            "CapAdd": [word.split("=", 1)[1] for word in config["runArgs"] if word.startswith("--cap-add=")],
            "RestartPolicy": {"Name": "no"},
            "Runtime": next(word.split("=", 1)[1] for word in config["runArgs"] if word.startswith("--runtime=")),
            "SecurityOpt": ["no-new-privileges"],
            "NetworkMode": "bridge",
            "PidMode": "",
            "IpcMode": "private",
            "UTSMode": "",
            "UsernsMode": "",
            "CgroupnsMode": "private",
        },
        "State": {"Running": True},
        "NetworkSettings": {"Ports": {}, "Networks": {"bridge": {}}},
        "Mounts": [mount(item) for item in [config["workspaceMount"], *config.get("mounts", [])]],
    }
    (state / "up-entered").touch()
    wait_for_release("hold-before-create")
    if not image_path(record["Image"]).is_file():
        raise SystemExit(1)
    (state / f"{id}.container").write_text(json.dumps(record), encoding="utf-8")
    (state / "up-created").touch()
    wait_for_release("hold-after-create")
    returned = (state / "up-return-id").read_text(encoding="utf-8") if (state / "up-return-id").exists() else id
    print(json.dumps({"outcome": "success", "containerId": returned}))


def inspect() -> None:
    path = state / f"{args[-1]}.container"
    if not path.is_file():
        raise SystemExit(1)
    record = json.loads(path.read_text(encoding="utf-8"))
    overrides = state / "inspect-overrides.json"
    if overrides.is_file():
        for key, value in json.loads(overrides.read_text(encoding="utf-8")).items():
            current = record
            *parents, field = key.split(".")
            for parent in parents:
                current = current[int(parent)] if isinstance(current, list) else current[parent]
            current[field] = value
    print(json.dumps([record]))


def remove_readonly(function: Callable[[str], object], path: str, error: BaseException) -> None:
    if function is not os.unlink or not isinstance(error, PermissionError):
        raise error
    Path(path).chmod(0o600)
    Path(path).parent.chmod(0o700)
    function(path)


append_json_line(state / "calls.jsonl", [name, *args])
if args[:1] == ["--host"]:
    args = args[2:]
image = json.loads((state / "image.json").read_text(encoding="utf-8"))
if name == "devcontainer" and args[:1] == ["up"]:
    up()
elif name == "devcontainer":
    print("0.0.0")
elif (state / "offline").exists():
    raise SystemExit(1)
elif args[:2] == ["context", "inspect"]:
    print((state / "endpoint").read_text(encoding="utf-8") if (state / "endpoint").exists() else "unix:///var/run/docker.sock")
elif args[:1] == ["info"]:
    engine = "replacement-engine" if (state / "engine-replaced").exists() else "fixture-engine"
    if ".OSType" in value("--format"):
        mode = state / "engine-os"
        arch = state / "engine-arch"
        print(mode.read_text(encoding="utf-8") if mode.exists() else "linux", arch.read_text(encoding="utf-8") if arch.exists() else "x86_64", engine)
    elif ".OperatingSystem" in value("--format"):
        print("native\nname=userns" if (state / "engine-remapped").exists() else "desktop")
    else:
        print(engine)
elif args[:2] == ["image", "inspect"]:
    if (state / "unreadable-image").exists():
        print("unreadable")
        raise SystemExit(0)
    images = [find_image(reference) for reference in args[2:]]
    if None in images:
        print("Error: No such image", file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps(images))
elif args[:2] == ["image", "ls"]:
    filters = dict(args[index + 1].removeprefix("label=").split("=", 1) for index, word in enumerate(args) if word == "--filter")
    candidates = [json.loads(path.read_bytes()) for path in sorted((state / "images").iterdir())]
    for candidate in sorted(candidates, key=lambda image: image.get("BuildOrder", 0), reverse=True):
        if filters.items() <= (candidate["Config"].get("Labels") or {}).items():
            print(candidate["Id"])
elif args[:2] == ["image", "tag"]:
    candidate = find_image(args[-2])
    assert candidate is not None
    old = find_image(args[-1])
    if old is not None and old["Id"] != candidate["Id"]:
        old["RepoTags"].remove(args[-1])
        record_image(old)
    tag_image(candidate, args[-1])
elif args[:2] == ["image", "rm"]:
    assert "--force" not in args
    assert "-f" not in args
    reference = args[-1]
    candidate = find_image(reference)
    if candidate is None:
        raise SystemExit(1)
    if reference != candidate["Id"]:
        candidate["RepoTags"].remove(reference)
        record_image(candidate)
        image_alias(reference).unlink()
    elif any(json.loads(path.read_text(encoding="utf-8")).get("Image") == reference for path in state.glob("*.container")):
        raise SystemExit(1)
    else:
        # A classic-store ID removal accepts one tag, unless a child or container uses the image.
        if len(candidate.get("RepoTags", [])) > 1 or candidate.get("RepoDigests"):
            raise SystemExit(1)
        if any(json.loads(path.read_bytes()).get("Parent") == reference for path in (state / "images").iterdir()):
            raise SystemExit(1)
        for tag in candidate.get("RepoTags", []):
            image_alias(tag).unlink()
        image_path(reference).unlink()
elif args[:1] == ["build"]:
    if args[-1] == "-":
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|*") as context:
            files = {}
            for entry in context:
                content = context.extractfile(entry) if entry.isfile() else None
                files[entry.name] = content.read() if content is not None else None
        capture = {
            "dockerfile": files[value("--file")].decode("utf-8"),
            "files": sorted(files),
            "secret_names": sorted(name for name in os.environ if name.endswith("_TOKEN")),
        }
    else:
        context_path = Path(args[-1])
        capture = {
            "dockerfile": Path(value("--file")).read_text(encoding="utf-8"),
            "files": sorted(path.relative_to(context_path).as_posix() for path in context_path.rglob("*") if path.is_file()),
        }
    builds_file = state / "build.json"
    builds = json.loads(builds_file.read_text(encoding="utf-8")) if builds_file.exists() else []
    builds_file.write_text(json.dumps([*builds, capture]), encoding="utf-8")
    if (state / "fail-build").exists():
        print((state / "fail-build").read_text(encoding="utf-8") or "build failed", file=sys.stderr)
        raise SystemExit(1)
    if os.environ.get("DOCKER_BUILDKIT") == "0":
        assert "--pull=false" in args
        labels = dict(args[index + 1].split("=", 1) for index, word in enumerate(args) if word == "--label")
        build_args = dict(args[index + 1].split("=", 1) for index, word in enumerate(args) if word == "--build-arg")
        inherited = {}
        if "BASE_IMAGE" in build_args:
            parent = find_image(build_args["BASE_IMAGE"])
            assert parent is not None
            inherited = parent["Config"].get("Labels") or {}
            if "TOOL_VERSION" in build_args:
                assert inherited.get("io.legion.container.kind") != "tool"
        elif capture["dockerfile"].startswith("FROM sha256:"):
            parent = find_image(capture["dockerfile"].split()[1])
            assert parent is not None
            image["Parent"] = parent["Id"]
            image["Config"] = parent["Config"]
            image["RootFS"] = {"Layers": ["sha256:" + hashlib.sha256(capture["dockerfile"].encode()).hexdigest()]}
        if "TOOL_VERSION" in build_args:
            latest = state / "latest-version"
            image["Version"] = build_args["TOOL_VERSION"] or (latest.read_text(encoding="utf-8") if latest.is_file() else "1.2.3")
        image["Config"]["Labels"] = {**inherited, **(image["Config"].get("Labels") or {}), **labels}
        image["Architecture"] = value("--platform").split("/")[1]
        image["Id"] = "sha256:" + hashlib.sha256(json.dumps([len(builds), image]).encode()).hexdigest()
        image["BuildOrder"] = len(builds)
    Path(value("--iidfile")).write_text(image["Id"], encoding="utf-8")
    record_image(image)
    if "--tag" in args:
        tag_image(image, value("--tag"))
elif args[:1] == ["pull"]:
    reference = args[-1]
    image["RepoDigests"] = [reference]
    record_image(image)
    image_alias(reference).write_text(image["Id"], encoding="utf-8")
elif args[:1] == ["run"] and args[-2:] == ["-s", "base"]:
    assert image_path(args[-3]).is_file()
    assert b"check_base" in sys.stdin.buffer.read()
    check = state / "base-check"
    if check.is_file():
        missing = check.read_text(encoding="utf-8")
        if missing == "POSIX shell":
            print('exec: "/bin/sh": no such file or directory', file=sys.stderr)
            raise SystemExit(127)
        print(missing)
        raise SystemExit(1)
elif args[:1] == ["run"] and args[-1:] == ["--version"]:
    candidate = find_image(args[args.index("--entrypoint") + 2])
    assert candidate is not None
    mismatch = state / "version-mismatch"
    version = mismatch.read_text(encoding="utf-8") if mismatch.is_file() else candidate["Version"]
    banners = {"codex": f"codex-cli {version}", "copilot": f"GitHub Copilot CLI {version}.", "claude": f"{version} (Claude Code)"}
    program = next(word for word in args if word.startswith("/usr/local/bin/"))
    print(banners[program.rsplit("/", 1)[-1]])
elif args[:1] == ["run"] and "--tty" in args:
    assert args.count("--mount") == 1
    assert "--pull=never" in args
    assert find_image(next(arg for arg in args if arg.startswith("sha256:"))) is not None
    source = mount(value("--mount"))["Source"]
    if "COPILOT_HOME=/member/account" in args:
        assert args[-3:] == ["/usr/local/bin/copilot", "login", "--device-code"]
        raise SystemExit(0)
    login = "auth.json" if "CODEX_HOME=/member/account" in args else ".credentials.json"
    (Path(source) / login).write_text("{}", encoding="utf-8")
elif args[:1] == ["inspect"]:
    inspect()
elif args[:1] == ["stop"]:
    id = args[-1]
    path = state / f"{id}.container"
    record = json.loads(path.read_text(encoding="utf-8"))
    if (state / "fail-stop").exists():
        raise SystemExit(1)
    (state / "stop-entered").touch()
    wait_for_release("hold-stop")
    pid_file = state / f"{id}.writer"
    if pid_file.is_file():
        import psutil

        try:
            process = psutil.Process(int(pid_file.read_text(encoding="ascii")))
            process.kill()
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            pass
    record["State"]["Running"] = False
    path.write_text(json.dumps(record), encoding="utf-8")
    (state / "stop-completed").touch()
    wait_for_release("hold-after-stop")
    if (state / "lose-stop-reply").exists():
        raise SystemExit(1)
elif args[:1] == ["ps"]:
    key, _, value_filter = value("--filter").partition("=")
    for path in state.glob("*.container"):
        if key == "id":
            matches = path.stem == value_filter
        else:
            label, _, token = value_filter.partition("=")
            matches = json.loads(path.read_text(encoding="utf-8"))["Config"]["Labels"].get(label) == token
        if matches:
            print(path.stem)
elif args[:1] == ["rm"]:
    if (state / "fail-remove").exists():
        raise SystemExit(1)
    (state / f"{args[-1]}.container").unlink()
    if (state / args[-1][:8]).is_dir():
        shutil.rmtree(state / args[-1][:8], onexc=remove_readonly)
elif args[:1] == ["exec"] and args[-2] == "check":
    missing = state / "missing-guest-tool"
    raise SystemExit(1 if missing.is_file() and missing.read_text(encoding="utf-8") == args[-1] else 0)
elif args[:1] in (["run"], ["exec"]) and "/opt/legion/guest.py" in args and "probe" in args:
    from docker_guest_fake import probe

    raise SystemExit(probe())
elif args[:1] == ["exec"] and "/opt/legion/guest.py" in args:
    from docker_guest_fake import helper

    helper()
elif args[:1] == ["cp"]:
    from docker_guest_fake import copy_result

    copy_result()
else:
    raise SystemExit(2)
