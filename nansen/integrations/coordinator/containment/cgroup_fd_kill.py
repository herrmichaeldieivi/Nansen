"""Root-assisted TEST-ONLY helper. Not a deployed privilege boundary."""
import sys
from .cgroup import CgroupIdentity
from .cgroup_fd import CgroupFD


def main():
    if len(sys.argv)!=4:raise SystemExit('expected path, inode and boot id')
    identity=CgroupIdentity(sys.argv[1],int(sys.argv[2]),sys.argv[3])
    with CgroupFD(identity) as handle:handle.kill()

if __name__=='__main__':main()
