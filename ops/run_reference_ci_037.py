"""Drive signed synthetic 024 report publication through an isolated Buildbot scheduler and worker."""
from contextlib import closing
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

SELF=Path(__file__).resolve()
ROOT=SELF.parents[1]
BASE=ROOT/"evidence/system-revision/005"
AREA=BASE/"remediation-037/node-work/buildbot"
TOOLS=Path(os.environ["LOCALAPPDATA"])/"EAIEF/tools/buildbot-4.3.0"
SCRIPTS=TOOLS/"venv/Scripts"
TEMP=(Path(os.environ["LOCALAPPDATA"])/"Temp").resolve()
CANDIDATE=BASE/"release-024/candidate/EAIEF-REF.zip"
PUBLISHER=ROOT/"tests/reference_revision/report_lifecycle.py"
FIXTURE=ROOT/"evidence/reference-revision/20261130/admission/w08-platform-004/fixture.json"
WORKER="eaief-local-report-worker"
BUILDER="eaief-024-report-reference"


def now():return datetime.now(timezone.utc).isoformat()


def configure(publish,oracle):
    from buildbot.plugins import schedulers,steps,util,worker
    factory=util.BuildFactory()
    for name,cmd in (("publish-and-rollback",publish),("independent-recipient-readback",oracle)):
        factory.addStep(steps.ShellCommand(name=name,command=cmd,logEnviron=False,haltOnFailure=True,timeout=900))
    return dict(workers=[worker.LocalWorker(WORKER)],protocols={},schedulers=[
        schedulers.Periodic(name="isolated-report-revision",builderNames=[BUILDER],periodicBuildTimer=86400)],
        builders=[util.BuilderConfig(name=BUILDER,workernames=[WORKER],factory=factory)],
        buildbotNetUsageData=None,db={"db_url":"sqlite:///state.sqlite"},www={})


def controller(folder):
    from twisted.internet import defer,task
    from twisted.python import log
    from buildbot.master import BuildMaster
    log.startLogging(sys.stdout)
    @defer.inlineCallbacks
    def execute(reactor):
        master=BuildMaster(str(folder),"master.cfg",reactor=reactor)
        yield master.startService()
        try:
            for _ in range(720):
                with closing(sqlite3.connect(folder/"state.sqlite")) as conn:
                    rows=conn.execute("select results from builds where complete_at is not null").fetchall()
                if rows:
                    if rows!=[(0,)]:raise RuntimeError("Buildbot reported "+repr(rows))
                    return
                yield task.deferLater(reactor,2,lambda:None)
            raise TimeoutError("No completed CI build in its registered execution window")
        finally:
            yield master.stopService()
    task.react(execute)


def run(attempt,smoke):
    sys.path.insert(0,str(ROOT/"ops"))
    from verify_system_reuse import checked,read,ref
    from verify_system_root_causes_025 import immutable
    if not attempt.isdigit() or len(attempt)!=3:raise ValueError("Three-digit attempt required")
    test=AREA/("smoke" if smoke else "run")/attempt
    test.mkdir(parents=True,exist_ok=True)
    if (test/"end.json").exists():return ref(test/"end.json")
    supply=json.loads((TOOLS/"supply.json").read_bytes())
    packages={}
    for pkg in supply["install"]:
        meta=pkg["metadata"];url=pkg["download_info"]
        packages[meta["name"].lower()]=dict(version=meta["version"],sha256=url["archive_info"]["hashes"]["sha256"],origin=url["url"])
    assert packages["buildbot"]["sha256"]=="5cd502825b1bbacda2ac0b24e6da5107dbbc2c54f80cd53100f85a5b2e30c400"
    assert packages["buildbot-worker"]["sha256"]=="cbde571bb635a84c3f9e1395d27f760d8cc02956c55765f19869cf1319e2ea19"
    assets=immutable(AREA/"supply.json",packages)
    checker=SELF.with_name("verify_reference_ci_037.py")
    dataset=ref(FIXTURE)
    native=test/"native"
    tag=["-I","-B","-X","utf8"]
    if smoke:
        publish=[sys.executable,"-c","print('EAIEF CI scheduler checkout')"]
        oracle=[sys.executable,"-c","print('EAIEF CI step readback')"]
    else:
        publish=list(map(str,[TEMP/"e3q11a/service/python.exe",*tag,PUBLISHER,native,sys.executable]))
        oracle=list(map(str,[sys.executable,*tag,checker,"readback",native,test/"readback.json"]))
    plan=test/"registration.json"
    config=("import sys\nsys.path.insert(0,"+repr(str(SELF.parent))+")\n"
            "from run_reference_ci_037 import configure\nBuildmasterConfig=configure("+repr(publish)+","+repr(oracle)+")\n")
    cfg=test/"master.cfg"
    if not cfg.exists():cfg.write_bytes(config.encode())
    assert cfg.read_bytes()==config.encode()
    reg=immutable(plan,dict(registered_at=read(plan)["registered_at"] if plan.exists() else now(),
        candidate=ref(CANDIDATE),dataset=dataset,driver=ref(SELF),oracle=ref(checker),fixture_runner=ref(PUBLISHER),
        tool_supply=assets,settings=ref(cfg),smoke=smoke,worker=WORKER,builder=BUILDER,
        operation="Start a fresh local Buildbot 4.3.0 controller and local worker. The CI job runs the actual 024 release through all 30 source watermark changes and 30 rollbacks. A second CI step independently reads every subscription and signed source."))
    if (test/"controller.log").exists():raise RuntimeError("Attempt already started; retain its logs and use a new attempt")
    env={k:v for k,v in os.environ.items() if k.upper() in {
        "SYSTEMROOT","WINDIR","SYSTEMDRIVE","COMSPEC","PATH","PATHEXT","USERPROFILE","APPDATA","LOCALAPPDATA",
        "HOMEDRIVE","HOMEPATH","PROCESSOR_ARCHITECTURE","NUMBER_OF_PROCESSORS","PROGRAMFILES","PROGRAMFILES(X86)","PROGRAMDATA"}}
    env.update(TEMP=str(TEMP),TMP=str(TEMP),EAIEF_REPORT_REFERENCE_BUILD=str(CANDIDATE),PYTHONUTF8="1",
               DO_NOT_TRACK="1",DBT_SEND_ANONYMOUS_USAGE_STATS="false")
    started=now()
    with TemporaryDirectory(dir=TEMP,prefix="eaief-ci-037-") as tmp:
        folder=Path(tmp).resolve()
        with (test/"controller.log").open("xb") as trace:
            def command(args,timeout):
                return subprocess.run(list(map(str,args)),cwd=folder,env=env,stdout=trace,stderr=subprocess.STDOUT,timeout=timeout)
            init=command([SCRIPTS/"buildbot.exe","create-master",folder],120)
            if init.returncode:raise RuntimeError("Buildbot initialization failed; see controller.log")
            shutil.copyfile(checked(ref(cfg)),folder/"master.cfg")
            active=command([SCRIPTS/"python.exe",*tag,SELF,"controller",folder],1500)
        if (folder/"state.sqlite").exists():
            with closing(sqlite3.connect((folder/"state.sqlite").as_uri()+"?mode=ro",uri=True)) as source, closing(sqlite3.connect(test/"ci.sqlite")) as dest:
                source.backup(dest)
        if active.returncode:raise RuntimeError("Buildbot failed; see captured database and controller.log")
    result=dict(registration=reg,candidate=ref(CANDIDATE),started_at=started,ended_at=now(),database=ref(test/"ci.sqlite"),controller=ref(test/"controller.log"))
    if not smoke:result.update(readback=ref(test/"readback.json"),summary=ref(native/"summary.json"),protocol=ref(native/"protocol.json"))
    return immutable(test/"end.json",result)


if __name__=="__main__":
    if sys.argv[1]=="controller":controller(Path(sys.argv[2]).resolve())
    else:print(run(sys.argv[2],sys.argv[1]=="smoke"))
