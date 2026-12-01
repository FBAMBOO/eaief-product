"""Exercise the corrected workspace component manifest on the same sealed 016-r2 package."""
import argparse
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import system_release_016 as release


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["build","quantity","child","lifecycle","installation",
                                          "freeze-operations","operations","worker"])
    parser.add_argument("args",nargs="*")
    args=parser.parse_args()
    initial=release.OUT
    release.OUT=initial/"r2"
    release.PKG=release.OUT/"candidate/EAIEF-REF.zip"
    release.CHECK=release.OUT/"quantity"
    release.__file__=str(Path(__file__).resolve())
    if args.action=="build":
        release.prior.release.build(release.PKG.parent,initial/"candidate/EAIEF-REF.zip",
             ["src/eaief/context/reviewed_context.py","integrations/20261130/context-inspector/development-components.json",
              "integrations/20261130/context-inspector/workspace.py"])
    elif args.action=="quantity":
        release.run_quantity()
    elif args.action=="child":
        app,work=map(Path,args.args)
        release.study.OUT=release.prior.OUT=release.CHECK
        release.prior.execute(app,work)
        extra=work/"additional";extra.mkdir()
        release.live_checks(app,extra)
    elif args.action=="lifecycle":
        with TemporaryDirectory(prefix="eaief016r2-deploy-") as temp, ZipFile(release.PKG) as archive:
            home=Path(temp)
            for name in ("manager.py","profiles.json","schema.sql"):
                (home/name).write_bytes(archive.read("ops/deploy/"+name))
            sys.path.insert(0,str(home))
            import manager
            runpy.run_path(str(release.ROOT/"tests/deploy/lifecycle.py"))["run"](release.ROOT/".runtime/verified",release.OUT/"lifecycle")
    elif args.action=="installation":
        sys.path.insert(0,str(release.ROOT/"tests/reference_revision"))
        import launcher_shutdown as launcher
        class Paths:
            def __truediv__(self,name):
                return {"launcher-shutdown-regression":release.OUT/"installation","reference-product-012":release.PKG.parent}[name]
        launcher.RUN=Paths()
        for variant in ("registered","isolated"):
            launcher.run("016-r2",variant)
    else:
        import system_operations_retest as retest
        ops=retest.trial
        ops.OUT=release.OUT/"operations";ops.ZIP=release.PKG;ops.SCRIPT=Path(__file__).resolve()
        retest.VERSION="016-r2"
        if args.action=="freeze-operations":
            ops.OUT.mkdir(exist_ok=True)
            file=ops.OUT/"protocol.json"
            if not file.exists():ops.save(file,ops.protocol())
            assert ops.read(file)==ops.protocol()
            print(ops.ref(file))
        elif args.action=="operations":
            ops.execute()
        else:
            phase,mode,work,dest,port=args.args
            ops.worker(phase,mode,Path(work),Path(dest),int(port))
