"""Local synthetic PID-namespace termination demo; does NOT control coordinator recovery."""
from demo.durable_execution import portal
from nansen.integrations.coordinator.containment.supervisor import MockNamespaceSupervisor


def main():
    with portal() as url:
        supervisor=MockNamespaceSupervisor(url,delay=30)
        try:
            supervisor.start()
            before=supervisor._visible_live_members()
            print('MOCK: worker and Chromium namespace members:',len(before))
            proof=supervisor.terminate_and_verify()
            print('MOCK: PID namespace init exited; visible live members:',len(proof.visible_members))
            print('MOCK: no database recovery authority is conferred by this demo')
        finally:
            if supervisor.process.poll() is None:
                try: supervisor.terminate_and_verify()
                except Exception: supervisor.process.kill();supervisor.process.wait(timeout=5)
            supervisor.close()

if __name__=='__main__': main()
