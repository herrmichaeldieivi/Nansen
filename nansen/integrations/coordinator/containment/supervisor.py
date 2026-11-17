"""Experimental local Linux PID-namespace supervisor for a fixed mock workload.

Not a security sandbox: no cgroup resources, network namespace or live connector.
Not yet connected to the PostgreSQL coordinator or its recovery path.
"""
from __future__ import annotations
import ctypes
import os
import select
import signal
import subprocess
import sys
import time
from dataclasses import dataclass


class ContainmentError(RuntimeError): pass


def _birth(pid):
    text=open(f'/proc/{pid}/stat').read()
    fields=text[text.rfind(')')+2:].split()
    return int(fields[19])  # /proc stat field 22, remainder begins at field 3


def _readline_with_timeout(stream,timeout):
    ready,_,_=select.select([stream],[],[],timeout)
    if not ready: raise ContainmentError('worker startup timed out')
    line=stream.readline().strip()
    if not line: raise ContainmentError('worker exited during startup')
    return line


def _parent_death_signal():
    # Runs before exec. The extra parent check closes the parent-death race.
    parent=os.getppid()
    if ctypes.CDLL(None,use_errno=True).prctl(1,signal.SIGKILL,0,0,0)!=0:
        os._exit(125)
    if os.getppid()!=parent: os._exit(125)


@dataclass(frozen=True)
class DeathEvidence:
    namespace_inode: int
    init_pid: int
    init_birth: int
    launcher_exit: int
    visible_members: tuple[int,...]
    origin: str='MOCK_LOCAL_PID_NAMESPACE'


class MockNamespaceSupervisor:
    """One disposable workload. No arbitrary program/URL or real applicant data.

    The pidfd is held in this process, so supervisor restart recovery is NOT yet
    implemented. Any verification error raises and must never authorise recovery.
    """
    def __init__(self,url: str, *, delay=30, _test_launcher_prefix=None):
        if not hasattr(os,'pidfd_open') or not hasattr(signal,'pidfd_send_signal'):
            raise ContainmentError('Linux pidfd support required')
        self.process=subprocess.Popen((_test_launcher_prefix or []) + ['unshare','-Urpf','--mount-proc',sys.executable,'-m',
            'nansen.integrations.coordinator.containment.worker',url,str(delay)],
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            text=True,bufsize=1,close_fds=True,start_new_session=True,preexec_fn=_parent_death_signal)
        self.pidfd=None
        try:
            if _readline_with_timeout(self.process.stdout,10)!='NAMESPACE_READY':
                raise ContainmentError('unexpected namespace handshake')
            candidates=[]
            pending=[self.process.pid]
            while pending:
                parent=pending.pop()
                try:
                    children=open(f'/proc/{parent}/task/{parent}/children').read().split()
                except FileNotFoundError:
                    continue
                for child in map(int,children):
                    pending.append(child)
                    try:
                        status=open(f'/proc/{child}/status').read()
                        if any(x.startswith('NSpid:') and len(x.split())>2 and x.split()[-1]=='1' for x in status.splitlines()):
                            candidates.append(child)
                    except FileNotFoundError:
                        continue
            if len(candidates)!=1: raise ContainmentError('namespace init identity ambiguous')
            self.init_pid=candidates[0]; self.init_birth=_birth(self.init_pid)
            self.namespace_inode=os.stat(f'/proc/{self.init_pid}/ns/pid').st_ino
            self.pidfd=os.pidfd_open(self.init_pid,0)
            status=open(f'/proc/{self.init_pid}/status').read()
            if not any(x.startswith('NSpid:') and x.split()[-1]=='1' for x in status.splitlines()):
                raise ContainmentError('namespace init not PID 1')
        except BaseException:
            self.process.kill(); self.process.wait(timeout=5)
            if self.pidfd is not None: os.close(self.pidfd)
            raise

    def start(self):
        self.process.stdin.write('START\n');self.process.stdin.flush()
        if _readline_with_timeout(self.process.stdout,15)!='BROWSER_READY':
            raise ContainmentError('browser did not start')

    def _visible_live_members(self):
        members=[]
        for name in os.listdir('/proc'):
            if not name.isdigit(): continue
            try:
                status=open(f'/proc/{name}/status').read()
                uid=next(line for line in status.splitlines() if line.startswith('Uid:')).split()[1]
                if int(uid)!=os.getuid(): continue
                state=next(line for line in status.splitlines() if line.startswith('State:')).split()[1]
                ino=os.stat(f'/proc/{name}/ns/pid').st_ino
                if ino==self.namespace_inode and state not in ('Z','X'):
                    members.append(int(name))
            except (FileNotFoundError,ProcessLookupError): continue
            except (PermissionError,StopIteration,ValueError) as e:
                raise ContainmentError('could not verify process namespace') from e
        return tuple(sorted(members))

    def terminate_and_verify(self,timeout=10):
        if self.pidfd is None: raise ContainmentError('no live identity handle')
        try:
            signal.pidfd_send_signal(self.pidfd,signal.SIGKILL)
        except ProcessLookupError:
            pass
        poll=select.poll();poll.register(self.pidfd,select.POLLIN)
        if not poll.poll(int(timeout*1000)):
            raise ContainmentError('namespace init did not exit; retain lock')
        try: exitcode=self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired as e: raise ContainmentError('launcher did not exit; retain lock') from e
        members=self._visible_live_members()
        if members: raise ContainmentError('namespace still has live processes; retain lock')
        return DeathEvidence(self.namespace_inode,self.init_pid,self.init_birth,exitcode,members)

    def close(self):
        if self.pidfd is not None:
            os.close(self.pidfd);self.pidfd=None
        for stream in (self.process.stdin,self.process.stdout,self.process.stderr):
            if stream: stream.close()


def watch_until_revoked(supervisor: MockNamespaceSupervisor, lease_is_valid, *, interval=0.1, timeout=30):
    """Fail closed on expiry OR inability to check. Blocks until test termination.

    This is not a durable daemon and does not update PostgreSQL or release locks.
    Calling code must not run recovery until it has verified an authoritative,
    lease-bound death record; this test-only evidence is not such a record.
    """
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        try:
            valid=lease_is_valid()
            if valid is not True:
                reason='EXPIRED_OR_REVOKED'
                break
        except Exception:
            reason='LEASE_CHECK_FAILED'
            break
        time.sleep(interval)
    else:
        raise ContainmentError('watchdog timed out while lease remained valid')
    return reason,supervisor.terminate_and_verify()
