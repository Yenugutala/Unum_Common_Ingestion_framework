"""Config-as-code repo: every approved request becomes a branch + PR; publish reads only from main.

PR_MODE=local  → PRs live in runtime/config-repo and are merged from the portal.
PR_MODE=github → branch is pushed to GITHUB_REPO, a real PR is opened, and merge happens on GitHub
                 (from the portal via the API, or by a reviewer on github.com).
"""
import threading

import requests
from git import Repo

from .config import CONFIG_REPO, GITHUB_REPO, GITHUB_TOKEN, PR_MODE

_lock = threading.RLock()
API = "https://api.github.com"
GITHUB = PR_MODE == "github"
_synced = False


def _gh(method, path, **kw):
    r = requests.request(method, f"{API}{path}", timeout=30, **kw,
                         headers={"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json",
                                  "X-GitHub-Api-Version": "2022-11-28"})
    if r.status_code >= 400:
        raise RuntimeError(f"GitHub API {method} {path} → {r.status_code}: {r.json().get('message', r.text)[:200]}")
    return r.json() if r.content else {}


def _remote_url():
    return f"https://x-access-token:{GITHUB_TOKEN}@github.com/{GITHUB_REPO}.git"


def repo_url():
    return f"https://github.com/{GITHUB_REPO}" if GITHUB else None


def _sync(r):
    """Make local main mirror origin/main (merges happen on GitHub)."""
    if "origin" in [x.name for x in r.remotes]:
        r.remotes.origin.set_url(_remote_url())
    else:
        r.create_remote("origin", _remote_url())
    r.git.fetch("origin", "--prune")
    r.git.checkout("main")
    if "origin/main" in r.git.branch("-r"):
        r.git.reset("--hard", "origin/main")
    else:
        r.git.push("origin", "main")


def repo():
    global _synced
    with _lock:
        if (CONFIG_REPO / ".git").exists():
            r = Repo(CONFIG_REPO)
        else:
            CONFIG_REPO.mkdir(parents=True, exist_ok=True)
            r = Repo.init(CONFIG_REPO, initial_branch="main")
            with r.config_writer() as cw:
                cw.set_value("user", "name", "Onboarding Portal")
                cw.set_value("user", "email", "portal@demo.local")
            (CONFIG_REPO / "README.md").write_text("# ingestion-config\n\nObject definitions, DDL, connector and "
                                                   "Control-M configs. Merged to main = deployed.\n")
            r.index.add(["README.md"])
            r.index.commit("chore: initialise ingestion config repo")
        if GITHUB and not _synced:
            _sync(r)
            _synced = True
        return r


def read_main(path):
    try:
        return repo().git.show(f"main:{path}")
    except Exception:
        return None


def list_main(prefix=""):
    names = repo().git.ls_tree("-r", "--name-only", "main").splitlines()
    return [n for n in names if n.startswith(prefix)]


def open_pr(branch, files, title, body):
    with _lock:
        r = repo()
        if GITHUB:
            _sync(r)
        r.git.checkout("main")
        if branch in [h.name for h in r.heads]:
            r.git.branch("-D", branch)
        r.git.checkout("-b", branch)
        for path, content in files.items():
            p = CONFIG_REPO / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
        r.index.add(list(files))
        r.index.commit(f"{title}\n\n{body}")
        diff = r.git.diff("main", branch)
        r.git.checkout("main")
        if not GITHUB:
            return None, None, diff
        r.git.push("origin", branch, "--force")
        pr = _gh("POST", f"/repos/{GITHUB_REPO}/pulls", json=dict(title=title, body=body, head=branch, base="main"))
        return pr["number"], pr["html_url"], diff


def pr_state(number):
    """open | merged | closed — straight from GitHub."""
    pr = _gh("GET", f"/repos/{GITHUB_REPO}/pulls/{number}")
    return "merged" if pr.get("merged") else pr["state"]


def merge(branch, title, number=None):
    with _lock:
        r = repo()
        if GITHUB:
            state = pr_state(number)
            if state == "closed":
                raise RuntimeError(f"PR #{number} was closed on GitHub without merging")
            if state == "open":
                _gh("PUT", f"/repos/{GITHUB_REPO}/pulls/{number}/merge",
                    json={"merge_method": "merge", "commit_title": f"Merge PR #{number}: {title}"})
            _sync(r)
        else:
            r.git.checkout("main")
            r.git.merge(branch, "--no-ff", "-m", f"Merge {branch}: {title}")
        return r.head.commit.hexsha[:8]
