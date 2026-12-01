set -eu
# This helper runs inside a fresh WSL2 mount, PID, IPC and network namespace.
assets=$1
weights=$2
fixture=$3
driver=$4
proof=$5
client=$6
mount --make-rprivate /
mount -t tmpfs -o size=1300m tmpfs /tmp
root=/tmp/eaief
mkdir -p "$root"
tar -xzf "$assets/runtime.tgz" -C "$root"
mkdir -p "$root/tmp" "$root/home/guest" "$root/work" "$root/dev" "$root/proc" "$root/tool" "$root/data" "$root/proof"
chmod 1777 "$root/tmp"
chown 61342:61342 "$root/home/guest" "$root/work"
for name in null random urandom; do
  touch "$root/dev/$name"
  mount --bind "/dev/$name" "$root/dev/$name"
done
mount -t proc proc "$root/proc"
for name in codex claude; do
  touch "$root/tool/$name"
  mount --bind "$assets/$name" "$root/tool/$name"
  mount -o remount,bind,ro "$root/tool/$name"
done
touch "$root/data/model.gguf"
mount --bind "$weights" "$root/data/model.gguf"
mount -o remount,bind,ro "$root/data/model.gguf"
ip link set lo up
cp "$fixture" "$root/fixture.json"
cp "$driver" "$root/inside.py"
status=0
env -i HOME=/home/guest PATH=/usr/bin:/bin:/tool LANG=C.UTF-8 /usr/sbin/chroot "$root" /usr/bin/python3 -I -B /inside.py --native-chat "$client" || status=$?
cp -a "$root/proof/." "$proof/"
exit "$status"
