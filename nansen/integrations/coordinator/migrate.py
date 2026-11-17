"""Offline MOCK schema provisioning only. Never run in coordinator processes.

NANSEN_MIGRATOR_DSN is a privileged provisioning secret. Do not pass it to
runtime services; use a disposable database for this experimental prototype.
"""
import argparse
import os
from .restricted import migrate_offline


def main():
    parser=argparse.ArgumentParser(description='Offline mock-only coordinator migrations')
    parser.add_argument('--schema',required=True)
    parser.add_argument('--owner-role',required=True,help='pre-existing restricted NOLOGIN NOINHERIT owner')
    args=parser.parse_args()
    dsn=os.environ.get('NANSEN_MIGRATOR_DSN')
    if not dsn:parser.error('NANSEN_MIGRATOR_DSN is required in the offline provisioner only')
    migrate_offline(dsn,args.schema,args.owner_role)
    print('Mock schema migrations applied; no worker service has been enabled.')

if __name__=='__main__':main()
