"""Config-as-code repo: every approved request becomes a branch + PR; publish reads only from main."""
import threading

import requests
from git import Repo

from .config import CONFIG_REPO, GITHUB_REPO, GITHUB_TOKEN, PR_MODE

_lock = threading.RLock()
API = "https://api.github.com"


def _gh(method, path, **kw):
    r = requests.request(method, f"{API}{path}", timeout=20, **kw,
                         headers={"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json"})
    r.raise_for_status()
    return r.json()


def repo():
    with _lock:
        if (CONFIG_REPO / ".git").exists():
            return Repo(CONFIG_REPO)
        CONFIG_REPO.mkdir(parents=True, exist_ok=True)
        r = Repo.init(CONFIG_REPO, initial_branch="main")
        with r.config_writer() as cw:
            cw.set_value("user", "name", "Onboarding Portal")
            cw.set_value("user", "email", "portal@demo.local")
        (CONFIG_REPO / "README.md").write_text("# ingestion-config\n\nObject definitions, DDL and connector configs. "
                                               "Merged to main = deployed.\n")
        r.index.add(["README.md"])
        r.index.commit("chore: initialise ingestion config repo")
        if PR_MODE == "github":
            r.create_remote("origin", f"https://x-access-token:{GITHUB_TOKEN}@github.com/{GITHUB_REPO}.git")
            r.git.push("origin", "main", "--force")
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
        number, url = None, f"local://{CONFIG_REPO}#{branch}"
        if PR_MODE == "github":
            r.git.push("origin", branch, "--force")
            pr = _gh("POST", f"/repos/{GITHUB_REPO}/pulls", json=dict(title=title, body=body, head=branch, base="main"))
            number, url = pr["number"], pr["html_url"]
        return number, url, diff


def github_merged(number):
    return bool(_gh("GET", f"/repos/{GITHUB_REPO}/pulls/{number}").get("merged"))


def merge(branch, title, number=None):
    with _lock:
        r = repo()
        r.git.checkout("main")
        if PR_MODE == "github":
            if not github_merged(number):
                raise RuntimeError("PR is not merged on GitHub yet")
            r.git.pull("origin", "main")
        else:
            r.git.merge(branch, "--no-ff", "-m", f"Merge {branch}: {title}")
        return r.head.commit.hexsha[:8]
