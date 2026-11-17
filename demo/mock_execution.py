"""Run a synthetic My assist browser journey. Never use real applicant data."""
from __future__ import annotations

import asyncio
import socket
import threading
import time

import uvicorn
from nansen.integrations.myassist_mock.app import create_app
from nansen.integrations.myassist_mock.execution import Command, MockWorker, Op


async def journey(url: str):
    async with MockWorker(url) as worker:
        verifier = worker.new_test_verifier()
        actions = [
            Command(action_id='login', operation=Op.LOGIN),
            Command(action_id='course', operation=Op.SELECT_COURSE, course_ref='MOCK-CS-01'),
            Command(action_id='form', operation=Op.FILL_FORM),
            Command(action_id='upload', operation=Op.UPLOAD_DOCUMENT),
            Command(action_id='checkout', operation=Op.CHECKOUT),
            Command(action_id='student-finalises-mock', operation=Op.STUDENT_FINALISE),
            Command(action_id='reconcile', operation=Op.VERIFY_SUBMISSION),
            Command(action_id='close', operation=Op.CLOSE_SESSION),
        ]
        for action in actions:
            result = await worker.run(action)
            if not verifier.accept(result, action):
                raise RuntimeError('test provenance verification failed')
            print(f'{action.operation.value:20} {result.state:18} {result.code}')
            if result.state == 'FAILED_SAFE':
                raise RuntimeError(f'mock stopped: {result.code}')


def main():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(('127.0.0.1', 0)); sock.listen(128)
    server = uvicorn.Server(uvicorn.Config(create_app('lost_confirmation'), log_level='error'))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.01)
        if not server.started:
            raise RuntimeError('mock failed to start')
        print('SYNTHETIC ONLY: no real credentials, submissions, or payments')
        asyncio.run(journey(f'http://127.0.0.1:{sock.getsockname()[1]}'))
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


if __name__ == '__main__':
    main()
