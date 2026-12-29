"""An optional, fixed-endpoint check in the work sandbox. No CLI or project input."""
import json
from pathlib import Path
import subprocess
import sys

import native
import sandbox_check as sc

HOSTS = ("dl.google.com", "repo.maven.apache.org", "plugins.gradle.org", "services.gradle.org")
PROBE = r'''import concurrent.futures, http.client, json, socket, ssl, sys
def probe(host):
    conn=http.client.HTTPSConnection(host,timeout=6)
    try:
        conn.request("HEAD","/")
        return str(conn.getresponse().status)
    except socket.gaierror:
        return "dns"
    except ssl.SSLError:
        return "tls"
    except TimeoutError:
        return "timeout"
    except (OSError,http.client.HTTPException):
        return "connection"
    finally:
        conn.close()
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    hosts=sys.argv[1:]
    print(json.dumps(dict(zip(hosts,pool.map(probe,hosts)))))
'''


def diagnose(root, validate, grant, mxc):
    if not grant["network"]:
        raise ValueError("请先在开发权限中允许工程命令联网")
    exe=Path(sys.executable)
    if exe.name.lower()=="pythonw.exe":
        exe=exe.with_name("python.exe")
    phase="start"
    try:
        with native.isolated(root,50,mxc=mxc,grant=grant) as client:
            validate()
            phase="probe"
            result=client.request("command/exec",dict(
                command=[str(exe),"-I","-S","-B","-c",PROBE,*HOSTS],cwd=str(root),
                sandboxPolicy=sc.policy("work",grant),timeoutMs=20000))
            if result.get("exitCode")!=0:
                raise ValueError("process")
            data=json.loads(result["stdout"])
            if not isinstance(data,dict) or set(data)!=set(HOSTS) or not all(
                isinstance(v,str) and (v in ("dns","tls","timeout","connection") or
                len(v)==3 and v.isascii() and v.isdigit() and 100<=int(v)<600)
                for v in data.values()):
                raise ValueError("response")
            return dict(stage="complete",hosts=data,mxc=mxc)
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError):
        return dict(stage=phase,hosts={},mxc=mxc)
