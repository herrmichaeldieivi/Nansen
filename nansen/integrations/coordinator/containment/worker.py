"""Fixed synthetic workload run as PID 1 of a private test PID namespace."""
from __future__ import annotations
import asyncio
import ctypes
import os
import signal
import sys
from urllib.parse import urlsplit
from ...myassist_mock.execution import Command, MockWorker, Op


def main():
    url=sys.argv[1]; delay=float(sys.argv[2])
    u=urlsplit(url)
    if u.scheme!='http' or u.hostname!='127.0.0.1' or not u.port or u.path not in ('','/') or u.query or u.fragment:
        raise ValueError('only synthetic loopback origin allowed')
    if os.getpid()!=1: raise RuntimeError('mock worker requires its own PID namespace')
    # If its unshare launcher dies, namespace init is killed by the kernel.
    libc=ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGKILL, 0, 0, 0)!=0: raise OSError(ctypes.get_errno(),'pdeathsig')
    print('NAMESPACE_READY', flush=True)
    if sys.stdin.readline().strip()!='START': return
    async def run():
        async with MockWorker(url) as worker:
            r=await worker.run(Command(action_id='fixture-login',operation=Op.LOGIN))
            if r.state!='SUCCEEDED': raise RuntimeError('mock login failed')
            print('BROWSER_READY',flush=True)
            await asyncio.sleep(delay)
            r=await worker.run(Command(action_id='fixture-select',operation=Op.SELECT_COURSE,course_ref='MOCK-CS-01'))
            print('MOCK_EFFECT_'+r.code,flush=True)
            await asyncio.sleep(20)
    asyncio.run(run())

if __name__=='__main__': main()
