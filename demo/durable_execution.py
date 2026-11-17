"""MOCK ONLY. Run with NANSEN_TEST_POSTGRES_DSN; destroys its test schema at end."""
from __future__ import annotations
import asyncio
import os
import hashlib
import multiprocessing
import secrets
import socket
import threading
import time
import uuid
from contextlib import contextmanager
import psycopg
from psycopg import sql
import uvicorn
from nansen.integrations.coordinator.bridge import message, run_mock
from nansen.integrations.coordinator.contracts import ExecutionRequest
from nansen.integrations.coordinator.store import Coordinator, Rejected
from nansen.integrations.coordinator.trust import MockAuthenticator
from nansen.integrations.myassist_mock.app import create_app
from nansen.integrations.myassist_mock.execution import Command, MockWorker, Op

KEYS={'mock-worker-a':b'a'*32,'mock-worker-b':b'b'*32}  # PUBLIC TEST FIXTURES, NOT CREDENTIALS

def request(name,op,account='mock-account',parent=None):
    data={'course_ref':'MOCK-CS-01'} if op==Op.SELECT_COURSE else {}
    facts = {}
    if op in (Op.UPLOAD_DOCUMENT, Op.STUDENT_FINALISE):
        facts.update(document_ref='mock-certificate', document_sha256=hashlib.sha256(b'%PDF-1.4\n% synthetic fixture only\n').hexdigest())
    if op == Op.STUDENT_FINALISE: facts.update(amount='75.00', currency='EUR')
    return ExecutionRequest(tenant_id='mock-demo',account_id=account,resource_id='MOCK-CS-01',parent_action_id=parent,command=Command(action_id=name,operation=op,**data),**facts)

def claim(c,action,worker):
    return c.claim(c.auth.sign_claim(worker,action,secrets.token_hex(16)))

@contextmanager
def portal():
    sock=socket.socket();sock.bind(('127.0.0.1',0));sock.listen(128)
    server=uvicorn.Server(uvicorn.Config(create_app('lost_confirmation'),log_level='error'))
    t=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True);t.start()
    try:
        end=time.monotonic()+10
        while not server.started and t.is_alive() and time.monotonic()<end: time.sleep(.01)
        if not server.started: raise RuntimeError('mock portal startup failed')
        yield f'http://127.0.0.1:{sock.getsockname()[1]}'
    finally:
        server.should_exit=True;t.join(10);sock.close()

def main():
    # The old in-process worker journey has been removed: it bypassed physical
    # containment. This entry point now runs the bounded regression instead.
    from demo.strict_containment import main as strict_main
    strict_main()

if __name__ == '__main__':
    main()
