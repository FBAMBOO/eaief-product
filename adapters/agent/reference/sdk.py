"""The reference SDK cannot retarget its session to an external address."""
from contextlib import closing
from http.client import HTTPConnection
import json


class HostClient:
    def __init__(self,port,token,*,bridge=None):
        if type(port) is not int or not 0<port<=65535:raise ValueError("Invalid registered local port")
        self.port,self.token,self.bridge=port,token,bridge

    def request(self,operation=None,arguments=None):
        headers={"Authorization":"Bearer "+self.token,"EAIEF-Reference":"1","Content-Type":"application/json"}
        if self.bridge:headers["X-EAIEF-Bridge"]=self.bridge
        with closing(HTTPConnection("127.0.0.1",self.port,timeout=10)) as conn:
            if operation is None:conn.request("GET","/v1/capabilities",headers=headers)
            else:conn.request("POST","/v1/call",json.dumps(dict(operation=operation,arguments=arguments)),headers)
            response=conn.getresponse()
            return {"code":response.status,"body":json.loads(response.read())}
