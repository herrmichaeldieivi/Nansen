"""Real namespace/Chromium tests, strictly against a local synthetic portal."""
import os
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
import pytest
import uvicorn
pytest.importorskip('playwright.async_api')
from nansen.integrations.myassist_mock.app import create_app
from nansen.integrations.coordinator.containment.supervisor import MockNamespaceSupervisor
from tests.test_restricted_lifecycle_312 import env


def namespace_available():
    try:
        return subprocess.run(['unshare','-Urpf','--mount-proc','true'],capture_output=True,timeout=5).returncode==0
    except (OSError,subprocess.TimeoutExpired): return False

pytestmark=pytest.mark.skipif(not namespace_available(),reason='Linux unprivileged PID namespaces required for containment gate')

@contextmanager
def portal():
    app=create_app();sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen(128)
    server=uvicorn.Server(uvicorn.Config(app,log_level='error'))
    t=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True);t.start()
    try:
        deadline=time.monotonic()+10
        while not server.started and t.is_alive() and time.monotonic()<deadline: time.sleep(.01)
        assert server.started
        yield app,f'http://127.0.0.1:{sock.getsockname()[1]}'
    finally:
        server.should_exit=True;t.join(10);sock.close();assert not t.is_alive()


def test_kills_real_chromium_even_when_it_uses_another_process_group():
    with portal() as (app,url):
        s=MockNamespaceSupervisor(url,delay=2.5)
        try:
            s.start()
            live=s._visible_live_members()
            assert s.init_pid in live and len(live)>=3  # worker, Playwright, Chromium
            groups={os.getpgid(pid) for pid in live if os.path.exists(f'/proc/{pid}')}
            assert len(groups)>=2  # Chromium escapes the launcher's process group
            assert len(app.state.mock_sessions)==1
            proof=s.terminate_and_verify()
            assert proof.origin=='MOCK_LOCAL_PID_NAMESPACE' and proof.visible_members==()
            time.sleep(3)
            assert all(session.course is None for session in app.state.mock_sessions.values())
        finally:
            if s.process.poll() is None:
                try:s.terminate_and_verify()
                except Exception:s.process.kill();s.process.wait(timeout=5)
            s.close()


def test_unreleased_worker_does_not_launch_browser_or_execute():
    with portal() as (app,url):
        s=MockNamespaceSupervisor(url)
        try:
            assert len(app.state.mock_sessions)==0
            proof=s.terminate_and_verify()
            assert proof.visible_members==() and len(app.state.mock_sessions)==0
        finally:s.close()


def test_watchdog_stops_worker_when_lease_check_fails():
    from nansen.integrations.coordinator.containment.supervisor import watch_until_revoked
    with portal() as (_,url):
        s=MockNamespaceSupervisor(url,delay=3)
        try:
            s.start()
            def unavailable(): raise ConnectionError('synthetic DB outage')
            reason,proof=watch_until_revoked(s,unavailable,timeout=5)
            assert reason=='LEASE_CHECK_FAILED' and proof.visible_members==()
        finally:
            if s.process.poll() is None:
                try:s.terminate_and_verify()
                except Exception:s.process.kill();s.process.wait(timeout=5)
            s.close()


def test_watchdog_reads_actual_postgresql_lease_expiry(env):
    """Standalone namespace polling test; it is not a durable launch proof."""
    from psycopg import sql
    import psycopg
    from nansen.integrations.coordinator.containment.supervisor import watch_until_revoked
    from nansen.integrations.coordinator.containment.watchdog import MockDurableWatchdog
    from tests.test_restricted_lifecycle_312 import req
    schema,roles,dsn,co,worker,approver=env
    co.create(req());approver.approve('a');lease=worker.claim('a')
    with portal() as (_,url):
        s=MockNamespaceSupervisor(url,delay=4)
        try:
            s.start()
            # The admin connection only injects test clock expiry; it does not
            # create termination evidence or release the account lock.
            with psycopg.connect(os.environ['NANSEN_TEST_POSTGRES_DSN']) as db:
                db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
                db.execute("UPDATE leases SET expires_at=clock_timestamp()-interval '1 second' WHERE lease_id=%s",(lease['lease_id'],))
            def active():
                with co._connection() as db:
                    row=db.execute("SELECT status='ACTIVE' AND expires_at>clock_timestamp() AS valid FROM leases WHERE lease_id=%s",(lease['lease_id'],)).fetchone()
                    return bool(row and row['valid'])
            reason,proof=watch_until_revoked(s,active,timeout=5)
            assert reason=='EXPIRED_OR_REVOKED' and proof.visible_members==()
            # A separate namespace-only proof is NOT durable cgroup evidence.
            assert MockDurableWatchdog(co).run_once()=={lease['lease_id']:'HOLD_TERMINATION_SERVICE_NOT_IMPLEMENTED'}
            with co._connection() as db:
                assert db.execute('SELECT lease_id FROM account_locks WHERE lease_id=%s',(lease['lease_id'],)).fetchone()
                assert not db.execute('SELECT 1 FROM termination_evidence WHERE lease_id=%s',(lease['lease_id'],)).fetchone()
        finally:
            if s.process.poll() is None:
                try:s.terminate_and_verify()
                except Exception:s.process.kill();s.process.wait(timeout=5)
            s.close()


def test_supervisor_death_kills_namespace_init_before_delayed_mock_effect():
    import sys
    with portal() as (app,url):
        script='''
import sys,time
from nansen.integrations.coordinator.containment.supervisor import MockNamespaceSupervisor
s=MockNamespaceSupervisor(sys.argv[1],delay=2.5)
s.start()
print("SUPERVISOR_READY",s.init_pid,flush=True)
while True: time.sleep(1)
'''
        parent=subprocess.Popen([sys.executable,'-c',script,url],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            line=parent.stdout.readline().strip()
            assert line.startswith('SUPERVISOR_READY '), (line,parent.stderr.read() if parent.poll() is not None else '')
            init_pid=int(line.split()[1]); parent.kill();parent.wait(timeout=5)
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                try:
                    state=open(f'/proc/{init_pid}/status').read().split('State:')[1].strip()[0]
                    if state in 'ZX': break
                except FileNotFoundError: break
                time.sleep(.05)
            else: pytest.fail('namespace init survived supervisor death')
            time.sleep(3)
            assert len(app.state.mock_sessions)==1
            assert all(session.course is None for session in app.state.mock_sessions.values())
        finally:
            if parent.poll() is None: parent.kill();parent.wait(timeout=5)
