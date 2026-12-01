set -eu
mount --make-rprivate /
mount -t tmpfs -o size=700m tmpfs /tmp
root=/tmp/eaief
mkdir -p "$root"
tar -xzf "$1/runtime.tgz" -C "$root"
mkdir -p "$root/home/guest" "$root/work" "$root/tool" "$root/channel" "$root/dev" "$root/proc" "$root/tmp"
chmod 1777 "$root/tmp"
chown 61342:61342 "$root/home/guest" "$root/work"
for name in null random urandom; do
    touch "$root/dev/$name"
    mount --bind "/dev/$name" "$root/dev/$name"
done
mount -t proc proc "$root/proc"
touch "$root/tool/codex"
mount --bind "$1/codex" "$root/tool/codex"
mount -o remount,bind,ro "$root/tool/codex"
mount --bind "$3" "$root/channel"
cp "$2" "$root/probe.py"
ip link set lo up
env -i HOME=/home/guest CODEX_HOME=/home/guest/.codex PATH=/usr/bin:/bin:/tool LANG=C.UTF-8 /usr/sbin/chroot "$root" /usr/bin/python3 -I -B /probe.py client "$4"
