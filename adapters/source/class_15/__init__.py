"""Read a version-pinned local capture of a licensed official publication."""
from hashlib import sha256
from urllib.parse import urlsplit
from datetime import date
from ..native_records import port,require,resource
import json


def project(root,event,row,policy):
    address=urlsplit(row["url"])
    hosts=policy["hosts"]
    require(isinstance(hosts,list) and all(isinstance(host,str) and host.strip()==host and host for host in hosts)
            and address.scheme=="https" and address.username is None and address.password is None and address.port in (443,None)
            and address.hostname in hosts and policy["outbound"] is False,"publication origin or outbound scope")
    require(row["available"] is True and row["license"]==policy["license"]=="internal-citation"
            and row["document"]==event["source_key"],"availability, license or capture identity")
    require(type(row["revision"]) is int and row["revision"]==event["source_revision"]
            and type(row["version"]) is type(policy["version"]) and type(row["version"]) in (int,str)
            and row["version"]==policy["version"],"publication version")
    require(isinstance(row["published"],str) and date.fromisoformat(row["published"]).isoformat()==row["published"],"publication date")
    capture=resource(root,row["capture"])
    require(capture.stat().st_size<=262144,"publication exceeds capture budget")
    raw=capture.read_bytes()
    require(sha256(raw).hexdigest()==row["capture_sha256"],"archived publication bytes changed")
    content=json.loads(raw)
    require(all(type(content[k]) is type(row[k]) and content[k]==row[k]
                for k in ("url","version","published","license")),"publication metadata drift")
    section=content["sections"].get(row["section"])
    quote=row["quotation"]
    require(isinstance(section,str) and isinstance(quote,str) and quote and quote in section,"citation absent from captured section")
    return dict(url=row["url"],version=row["version"],section=row["section"],date=row["published"],quotation=quote,
                capture_sha256=row["capture_sha256"])


def open_source(catalog,native_root):
    return port(catalog,native_root,"S15",project)
