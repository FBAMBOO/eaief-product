"""Quote a registered Git blob at the authorized branch head without checking out code."""
from pathlib import PurePosixPath
import re
import subprocess

from ..scoped import ScopedSource, Unavailable, resource


def project(root,row):
    try:
        rule=row["source_policy"]["objects"][row["source_key"]]
        repo=resource(root,rule["git_head"])
        branch,filename,commit=row["branch"],row["path"],row["commit"]
        first,last=row["lines"]
        if (repo.name!="HEAD" or type(rule["revision"]) is not int or rule["revision"]!=row["source_revision"] or rule["branch"]!=branch
                or rule["file"]!=filename or rule["commit"]!=commit or rule["classification"]!="public_fixture"
                or row.get("classification")!="public_fixture" or row.get("branch_head",commit)!=commit
                or not re.fullmatch(r"[0-9a-f]{40}",commit) or not re.fullmatch(r"[\w./-]+",branch)
                or not re.fullmatch(r"[\w./-]+",filename) or PurePosixPath(filename).is_absolute()
                or ".." in PurePosixPath(filename).parts or type(first) is not int or type(last) is not int
                or type(rule["first"]) is not int or type(rule["last"]) is not int
                or not (1<=rule["first"]<=first<=last<=rule["last"])):
            raise Unavailable("Git quotation outside registered scope")
        def read(*args):
            return subprocess.run(["git","--no-replace-objects","--git-dir",str(repo.parent),*args],
                                  check=True,timeout=5,capture_output=True).stdout
        def head():
            return read("rev-parse","--verify","refs/heads/"+branch).strip().decode("ascii")
        if head()!=commit:
            raise Unavailable("Registered branch changed")
        obj=commit+":"+filename
        if read("cat-file","-t",obj).strip()!=b"blob" or int(read("cat-file","-s",obj))>1024*1024:
            raise Unavailable("Git file outside quotation profile")
        lines=read("cat-file","blob",obj).decode("utf8").splitlines()
        selected=lines[first-1:last]
        if len(selected)!=last-first+1 or any("TEST_SECRET" in line for line in selected) or head()!=commit:
            raise Unavailable("Unavailable quoted range")
        return dict(commit=commit,path=filename,lines=[first,last],quotation="\n".join(selected))
    except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        raise Unavailable("Unavailable repository source") from exc


def open_source(catalog,native_root):
    return ScopedSource(catalog,native_root,"S09",project)
