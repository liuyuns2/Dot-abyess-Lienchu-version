#!/usr/bin/env python3
"""驗證「玩家實際下載到的內容」是否等於 repo 現況，必要時清 jsDelivr 快取。

## 為什麼需要這支

`update_manifest.py` 只保證 **repo 內部** 一致（manifest 的 md5 對得上檔案）。
但玩家拿到的不是 repo，是 **CDN**：

    AbyssMod.cfg 的 CDN 直接填 cdn.jsdelivr.net/gh/...
      （raw.githubusercontent.com 那行是被註解掉的預設值，AbyssCdnRouter.dll 沒有參與）
      → jsDelivr 對「分支 ref」有快取（s-maxage=43200，最長 12 小時）

所以 push 完、manifest 全綠，玩家還是可能拿到**幾個 commit 前**的檔案。
兩種後果嚴重程度差很多：

| 檔案 | 執行期有無 md5 驗證 | 陳舊時的下場 |
|---|---|---|
| `names` / `ui_texts` / `add-on` / `other` | **有**（AbyssMod 比對 manifest） | 驗證失敗 → 退回本機舊快取，log 有 `Remote fetch failed` |
| `static` | **沒有**（AbyssStaticFix 抓完直接注入） | **靜默**注入舊 bundle，畫面一片日文，log 只印 `Injected N m_* tables` |

`static` 那條是真正的殺手：沒有任何錯誤訊息。

> 🩸 **2026-08-10 實際事故。** 18:43 推上【水着】ホノカ 的技能說明與角色名，
> 19:09 實機仍是日文。原因不在庫裡——查 `static/zh_Hant.json` 兩筆譯文都在。
> 是 jsDelivr 還在餵舊檔：
>   - `names` 給 609 條（新版 611），md5 對不上 → 退回舊快取 → 角色名沒翻
>   - `static` 給 128 表版本（新版 131），`m_character_action_skills/description`
>     只有 124 條 → 缺巻貝百華那幾條 → 技能說明沒翻
> 指紋：log 的 `Injected 127 m_* tables` 正好是舊版 static 的非空表數
> （現行版是 130）。當時 dump 也同步記下 `【水着】ホノカ` 與技能說明原句查無翻譯。

## 用法

    python tools/verify_cdn.py                  # 只檢查，有陳舊 exit 1
    python tools/verify_cdn.py --purge          # 檢查 → 清 jsDelivr → 重驗
    python tools/verify_cdn.py --fast           # 只驗 manifest/names/ui_texts/static
    python tools/verify_cdn.py --repo owner/name --branch main

**push 之後一定要跑一次**（見 HANDOVER.md 第 3、4 節）。

## raw 不一致時

玩家走的是 jsDelivr，raw 只用來診斷，所以 raw 有問題**不會跳過 purge**，
結束碼也只看 jsDelivr。raw 不一致有三種成因，工具會分開說：
抓不到（連線中斷，已重試）、還沒推上去、已推上去但 raw 自己的快取還沒過期（剛 push 的常態）。

## 清了還是舊的？

jsDelivr 的 purge 只清 Fastly/Cloudflare 邊緣，**清不掉它自己那層「分支 → commit」
的解析快取**。實測 purge 回 `finished`、`x-cache: MISS`，內容照樣是舊的。
這種情況只有兩條路：

1. 等（分支 ref 最長 12 小時會自己過期）。
2. **把 CDN 釘在 commit SHA**——SHA 形式的網址不吃分支快取，實測立刻正確。
   本工具偵測到這種狀況會直接印出可貼進 `AbyssMod.cfg` 的網址。

⚠️ 釘 SHA 之後每次改版都要換，不要長期留著。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

LANG = "zh_Hant"
ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "manifest" / f"{LANG}.json"

DEFAULT_REPO = "liuyuns2/Dot-abyess-Lienchu-version"
DEFAULT_BRANCH = "main"

# 只有 static 在執行期沒有 md5 驗證，陳舊時完全無聲，故單獨標記
SILENT_ON_STALE = {"static"}

# --fast 模式驗這幾個：改版時最常動、且涵蓋「角色名 / UI / masterdata」三條路
FAST_KEYS = {"manifest", "names", "ui_texts", "static"}

TIMEOUT = 180
ATTEMPTS = 3  # 大檔（novels_hmr_all 6 MB）偶爾會被中斷連線
RETRY_WAIT = 3
UA = {"User-Agent": "verify_cdn.py (+dotabyss localization)"}


def md5_bytes(raw: bytes) -> str:
    # 一律正規化成 LF 再算：.gitattributes 對 *.json 設了 eol=lf，
    # git blob 與 CDN 服務的都是 LF，工作區在 Windows 上常是 CRLF。
    return hashlib.md5(raw.replace(b"\r\n", b"\n")).hexdigest()


def compact_manifest_hash(manifest: dict) -> str:
    payload = {k: v for k, v in manifest.items() if k != "hash"}
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.md5(raw).hexdigest()


def manifest_targets(manifest: dict) -> list[tuple[str, str, str]]:
    """列出要驗的 (顯示名, repo 相對路徑, 期望 md5)。

    manifest 自己也要驗——它若陳舊，玩家會拿舊 hash 去比對新檔案，
    結果是「每個檔都驗證失敗」，比單一檔案陳舊更慘。
    """
    targets: list[tuple[str, str, str]] = [
        ("manifest", f"manifest/{LANG}.json", md5_bytes(MANIFEST_PATH.read_bytes()))
    ]
    for key, value in manifest.items():
        if key == "hash":
            continue
        if isinstance(value, str):
            targets.append((key, f"{key}/{LANG}.json", value))
        elif isinstance(value, dict):
            # manifest 的 add_on 對應磁碟上的 add-on/
            folder = "add-on" if key == "add_on" else key
            for sub, digest in value.items():
                targets.append((f"{key}.{sub}", f"{folder}/{sub}/{LANG}.json", digest))
    return targets


def check_local(targets: list[tuple[str, str, str]]) -> list[str]:
    """先確認 repo 自己是一致的——不然驗 CDN 沒有意義。"""
    bad = []
    for name, rel, expected in targets:
        if name == "manifest":
            continue
        path = ROOT / rel
        if not path.is_file():
            bad.append(f"{name}: 檔案不存在（{rel}）")
            continue
        actual = md5_bytes(path.read_bytes())
        if actual != expected:
            bad.append(f"{name}: manifest={expected} 檔案={actual}")
    return bad


def fetch(url: str) -> tuple[bytes, dict]:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return resp.read(), dict(resp.headers)


def fetch_retry(url: str) -> tuple[bytes, dict]:
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return fetch(url)
        except urllib.error.HTTPError as exc:
            # 404 之類重試也沒用；429 與 5xx 才值得等
            if attempt == ATTEMPTS or (exc.code != 429 and exc.code < 500):
                raise
        except Exception:  # noqa: BLE001 — 連線中斷、逾時、讀到一半斷線
            if attempt == ATTEMPTS:
                raise
        time.sleep(RETRY_WAIT * attempt)
    raise AssertionError("unreachable")


def purge(repo: str, branch: str, folder: str, rel: str) -> str:
    url = f"https://purge.jsdelivr.net/gh/{repo}@{branch}/{folder}/{rel}"
    try:
        body, _ = fetch(url)
        return json.loads(body.decode("utf-8", "replace")).get("status", "?")
    except Exception as exc:  # noqa: BLE001 — 清快取失敗不該中斷驗證
        return f"error: {exc}"


def probe(repo: str, branch: str, folder: str, rel: str, expected: str) -> dict:
    """抓 raw 與 jsDelivr 各一份，回報是否與期望的 md5 相符。"""
    result = {}
    sources = {
        "raw": f"https://raw.githubusercontent.com/{repo}/refs/heads/{branch}/{folder}/{rel}",
        "jsdelivr": f"https://cdn.jsdelivr.net/gh/{repo}@{branch}/{folder}/{rel}",
    }
    for label, url in sources.items():
        try:
            body, headers = fetch_retry(url)
            result[label] = {
                "md5": md5_bytes(body),
                "ok": md5_bytes(body) == expected,
                "size": len(body),
                "age": headers.get("age") or headers.get("Age") or "-",
            }
        except Exception as exc:  # noqa: BLE001
            result[label] = {"md5": None, "ok": False, "error": str(exc)}
    return result


def parse_opt(argv: list[str], flag: str, default: str) -> str:
    for i, arg in enumerate(argv):
        if arg == flag:
            if i + 1 >= len(argv):
                print(f"{flag} 後面要接值", file=sys.stderr)
                raise SystemExit(2)
            return argv[i + 1]
        if arg.startswith(flag + "="):
            return arg.split("=", 1)[1]
    return default


def head_sha(repo: str, branch: str) -> str | None:
    try:
        body, _ = fetch(f"https://api.github.com/repos/{repo}/commits/{branch}")
        return json.loads(body.decode("utf-8"))["sha"]
    except Exception:  # noqa: BLE001
        return None


def git(*args: str) -> bytes | None:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def is_pushed(repo: str, branch: str, rel: str, expected: str) -> bool | None:
    """遠端分支最新 commit 裡的檔案是否就是期望內容。查不出來回 None。"""
    out = git("ls-remote", f"https://github.com/{repo}.git", f"refs/heads/{branch}")
    if not out:
        return None
    sha = out.split()[0].decode()
    if git("cat-file", "-e", sha) is None:
        return None  # 遠端有本機沒抓過的 commit
    blob = git("show", f"{sha}:./{rel}")
    return blob is not None and md5_bytes(blob) == expected


def explain_raw(rows: list, repo: str, branch: str) -> None:
    """說明 raw 不一致的成因；只是診斷，不影響後續 purge。"""
    failed = [r for r in rows if r[3]["raw"].get("error")]
    differ = [r for r in rows if not r[3]["raw"]["ok"] and not r[3]["raw"].get("error")]
    if failed:
        print(f"\n⚠ raw 有 {len(failed)} 個檔案抓不到（重試後放棄），不代表沒推上去：{'、'.join(r[0] for r in failed)}")
    groups: dict = {True: [], False: [], None: []}
    for name, rel, expected, _ in differ:
        groups[is_pushed(repo, branch, rel, expected)].append(name)
    if groups[True]:
        print(f"\n⚠ 已推上去，只是 raw 自己的快取還沒過期（剛 push 的常態）：{'、'.join(groups[True])}")
    if groups[False]:
        print(f"\n✗ 沒推上去（或推到別的分支）：{'、'.join(groups[False])}")
        print(f"  → git status / git log origin/{branch} -1，確認 commit 真的 push 了。")
    if groups[None]:
        print(f"\n⚠ raw 內容不符，查不出有沒有推上去（先 git fetch 再看）：{'、'.join(groups[None])}")


def main() -> int:
    argv = sys.argv[1:]
    do_purge = "--purge" in argv
    fast = "--fast" in argv
    repo = parse_opt(argv, "--repo", DEFAULT_REPO)
    branch = parse_opt(argv, "--branch", DEFAULT_BRANCH)
    folder = parse_opt(argv, "--dir", ROOT.name)

    if not MANIFEST_PATH.is_file():
        print(f"找不到 manifest：{MANIFEST_PATH}", file=sys.stderr)
        return 1

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    targets = manifest_targets(manifest)
    if fast:
        targets = [t for t in targets if t[0] in FAST_KEYS]

    print(f"repo: {repo}@{branch}  資料夾: {folder}")
    print(f"驗 {len(targets)} 個檔案（--fast 只驗 4 個）\n")

    # 0. manifest 頂層 hash 自我一致
    want = compact_manifest_hash(manifest)
    if manifest.get("hash") != want:
        print(f"✗ manifest.hash 與內容不符：檔內={manifest.get('hash')} 應為={want}")
        print("  → 先跑 python tools/update_manifest.py")
        return 1

    # 1. repo 自己要先一致（CRLF 陷阱在這裡就會現形）
    local_bad = check_local(targets)
    if local_bad:
        print("✗ repo 內部就不一致，先修這個再談 CDN：")
        for line in local_bad:
            print("   ", line)
        print("  → python tools/update_manifest.py")
        return 1
    print("✓ repo 內部一致（manifest md5 == 檔案內容，已正規化 LF）\n")

    # 2. 驗 CDN
    stale_js: list[tuple[str, str, str]] = []
    rows = []
    for name, rel, expected in targets:
        res = probe(repo, branch, folder, rel, expected)
        rows.append((name, rel, expected, res))
        if not res["jsdelivr"]["ok"]:
            stale_js.append((name, rel, expected))

    def show(rows_):
        for name, rel, expected, res in rows_:
            mark = {k: ("✓" if v["ok"] else "✗") for k, v in res.items()}
            note = " ⚠ 執行期無驗證，陳舊時完全無聲" if name in SILENT_ON_STALE and not res["jsdelivr"]["ok"] else ""
            print(f"  raw {mark['raw']}  jsDelivr {mark['jsdelivr']}  {name:24} {rel}{note}")
            for label in ("raw", "jsdelivr"):
                info = res[label]
                if not info["ok"]:
                    if info.get("error"):
                        print(f"        {label}: 取不到 —— {info['error']}")
                    else:
                        print(
                            f"        {label}: md5={info['md5']} 應為={expected}"
                            f" size={info['size']} age={info['age']}"
                        )

    show(rows)

    raw_ok = all(r[3]["raw"]["ok"] for r in rows)
    if not raw_ok:
        explain_raw(rows, repo, branch)

    if not stale_js:
        who = "raw 與 jsDelivr 都" if raw_ok else "jsDelivr（玩家實際下載的來源）"
        print(f"\n✓ {who}等於 repo 現況，玩家重開遊戲就會拿到正確翻譯。")
        return 0

    print(f"\n✗ jsDelivr 有 {len(stale_js)} 個檔案陳舊或抓不到。")
    if not do_purge:
        print("  → 加 --purge 清快取後重驗。")
        return 1

    print("\n清 jsDelivr 快取：")
    for name, rel, _ in stale_js:
        print(f"  {purge(repo, branch, folder, rel):10} {name}")

    print("\n重驗：")
    rows2 = []
    for name, rel, expected in stale_js:
        res = probe(repo, branch, folder, rel, expected)
        rows2.append((name, rel, expected, res))
    show(rows2)

    still = [r for r in rows2 if not r[3]["jsdelivr"]["ok"]]
    if not still:
        print("\n✓ 清完已一致。")
        return 0

    unreachable = [r[0] for r in still if r[3]["jsdelivr"].get("error")]
    if len(unreachable) == len(still):
        print(f"\n✗ jsDelivr 抓不到 {len(still)} 個檔案（重試後放棄）：{'、'.join(unreachable)}")
        print("  這是連線或限流問題，不是陳舊，稍後再跑一次。")
        return 1

    # purge 清不掉 jsDelivr 自己那層「分支 → commit」解析快取
    print(f"\n✗ 清完仍有 {len(still)} 個陳舊或抓不到：{'、'.join(r[0] for r in still)}")
    print("  這是 jsDelivr 的分支 ref 解析快取，purge 清不到，最長 12 小時自己過期。")
    sha = head_sha(repo, branch)
    if sha:
        print("\n  要立刻生效就把 CDN 釘在 commit SHA（SHA 網址不吃分支快取）。")
        print("  AbyssMod.cfg → [Translation] CDN =")
        print(f"    https://cdn.jsdelivr.net/gh/{repo}@{sha}/{folder}")
        print("  ⚠️ 這是臨時手段，下次改版記得改回分支形式。")
    print("\n  另外注意：static 陳舊不會有任何錯誤訊息，別以為沒 log 就是好了。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
