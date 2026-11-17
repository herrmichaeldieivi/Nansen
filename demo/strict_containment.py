"""Strict mock demo is disabled while the trusted lifecycle is incomplete.

Never replace this with an in-process worker or privileged coordinator shortcut.
"""

def main():
    raise SystemExit('STRICT_MOCK_DEMO_BLOCKED: trusted launcher, independent termination and reconciliation are not implemented')

if __name__=='__main__':
    main()
