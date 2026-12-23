"""Mirror selected platforms without pulling image layers into Docker."""
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


def read_images(lines):
    images = {}
    targets = {}
    in_group = False
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("MULTI_ARCH_GROUP:"):
            in_group = True
            continue
        if not in_group:
            continue
        match = re.fullmatch(r"--platform(?:=|\s+)(\S+)\s+([^@\s]+)", line)
        if not match or match[2].startswith("-") or ":" not in match[2].split("/")[-1]:
            raise ValueError(f"images.txt 第 {number} 行格式错误: {line}")
        platform, image = match.groups()
        target = image.replace("/", "-")
        if targets.setdefault(target, image) != image:
            raise ValueError(f"多个镜像对应同一个目标: {target}")
        images.setdefault(image, set()).add(platform)
    return images


def inspect(ref, allow_missing=False):
    result = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", "--raw", ref],
        capture_output=True, text=True,
    )
    if result.returncode:
        error = result.stderr.strip()
        if allow_missing and (error.endswith(": not found") or "manifest unknown" in error.lower()):
            return {}
        raise RuntimeError(f"{ref}: {error}")
    return json.loads(result.stdout)


def select_digests(index, platforms):
    digests = {}
    for platform in sorted(platforms):
        matches = []
        for item in index.get("manifests", []):
            p = item.get("platform", {})
            base = f"{p.get('os')}/{p.get('architecture')}"
            if platform in (base, base + "/" + p.get("variant", "")):
                matches.append(item["digest"])
        if len(matches) != 1:
            raise ValueError(f"{platform} 匹配到 {len(matches)} 个清单，请检查平台及 variant")
        digests[platform] = matches[0]
    return digests


def matches_target(index, wanted):
    # Buildx 可能同时复制构建证明，它们不属于可运行的平台。
    platforms = [
        item for item in index.get("manifests", [])
        if item.get("annotations", {}).get("vnd.docker.reference.type") != "attestation-manifest"
    ]
    if len(platforms) != len(wanted):
        return False
    try:
        return select_digests({"manifests": platforms}, wanted) == wanted
    except ValueError:
        return False


def create_index(target, sources):
    subprocess.run(
        ["docker", "buildx", "imagetools", "create", "--tag", target, *sources],
        check=True, stderr=subprocess.PIPE, text=True,
    )


def copy_platforms(target, sources):
    try:
        create_index(target, sources)
    except subprocess.CalledProcessError as exc:
        # 部分 ACR 仓库拒绝 Buildx 自动附加的 OCI 构建证明。
        if "unknown manifest class for application/vnd.oci.empty.v1+json" not in (exc.stderr or ""):
            raise
        print("目标仓库不支持 OCI 构建证明，按摘要复制平台镜像", flush=True)
        repository = target.rsplit(":", 1)[0]
        local_sources = []
        for source in sources:
            destination = repository + "@" + source.rsplit("@", 1)[1]
            subprocess.run(
                ["skopeo", "copy", "--preserve-digests", "docker://" + source,
                 "docker://" + destination],
                check=True, stderr=subprocess.PIPE, text=True,
            )
            local_sources.append(destination)
        create_index(target, local_sources)


def sync(image, platforms, prefix):
    target = prefix + "/" + image.replace("/", "-")
    wanted = select_digests(inspect(image), platforms)
    if matches_target(inspect(target, allow_missing=True), wanted):
        print(f"跳过 {image}，摘要一致", flush=True)
        return

    # 固定到查询时的摘要，防止复制期间源标签更新。
    repository = image.rsplit(":", 1)[0]
    sources = [f"{repository}@{digest}" for digest in wanted.values()]
    print(f"同步 {image}", flush=True)
    copy_platforms(target, sources)
    if not matches_target(inspect(target), wanted):
        raise RuntimeError("同步后平台或摘要不一致")
    print(f"已验证 {image}", flush=True)


def images_at(revision):
    data = subprocess.check_output(
        ["git", "show", revision + ":images.txt"], text=True, stderr=subprocess.PIPE
    )
    return read_images(data.splitlines())


def previous_images(current):
    # push 可能包含多个提交。无清单变化时参考最近一次清单变更。
    before = os.getenv("BEFORE_SHA", "")
    try:
        if re.fullmatch(r"[0-9a-f]{40}", before) and before != "0" * 40:
            previous = images_at(before)
            if previous != current:
                return previous
        latest = subprocess.check_output(
            ["git", "log", "-1", "--format=%H", "--", "images.txt"], text=True
        ).strip()
        return images_at(latest + "^") if latest else {}
    except (OSError, subprocess.CalledProcessError, ValueError):
        print("无法读取旧清单，检查全部镜像", flush=True)
        return {}


def sync_batch(images, prefix):
    failed = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {pool.submit(sync, image, platforms, prefix): image
                for image, platforms in images.items()}
        for job in as_completed(jobs):
            try:
                job.result()
            except Exception as exc:
                failed.append(jobs[job])
                reason = getattr(exc, "stderr", None) or str(exc)
                reason = re.sub(r"\?\S+", "?[redacted]", reason)
                reason = " ".join(reason.split())[-650:].replace(prefix, "[target]")
                message = f"同步失败 {jobs[job]}: {reason}"
                if os.getenv("GITHUB_ACTIONS") == "true":
                    message = "::error::" + message.replace("%", "%25")
                print(message, flush=True)
    return failed


def main():
    images = read_images(Path("images.txt").read_text(encoding="utf-8").splitlines())
    prefix = os.environ["ALIYUN_REGISTRY"] + "/" + os.environ["ALIYUN_NAME_SPACE"]
    previous = previous_images(images)
    priority = {name: platforms for name, platforms in images.items()
                if previous.get(name) != platforms}
    remaining = {name: platforms for name, platforms in images.items() if name not in priority}
    failed = []
    if priority:
        print("优先同步清单变更: " + ", ".join(priority), flush=True)
        failed.extend(sync_batch(priority, prefix))
    if remaining:
        print("检查其余镜像的上游更新", flush=True)
        failed.extend(sync_batch(remaining, prefix))
    if failed:
        raise SystemExit("失败镜像: " + ", ".join(failed))


if __name__ == "__main__":
    main()
