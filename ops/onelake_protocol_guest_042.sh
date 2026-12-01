set -eu
mount --make-rprivate /
mount -t tmpfs -o size=420m tmpfs /tmp
root=/tmp/eaief
mkdir -p "$root"
tar -xzf "$1" -C "$root"
mkdir -p "$root/input" "$root/tool" "$root/work" "$root/dev" "$root/proc" "$root/output" "$root/tmp"
chmod 1777 "$root/tmp"
chown 61342:61342 "$root/work"
for device in null random urandom; do
    touch "$root/dev/$device"
    mount --bind "/dev/$device" "$root/dev/$device"
done
mount -t proc proc "$root/proc"
for name in entra-emulator fabric-emulator; do
    cp "$2/$name" "$root/tool/$name"
    chmod 0555 "$root/tool/$name"
done
cp "$2/test-registration.json" "$root/input/test-registration.json"
cp "$3" "$root/input/tables.zip"
cp "$4" "$root/probe.py"
mount --bind "$5" "$root/output"
ip link set lo up
env -i HOME=/work PATH=/usr/bin:/bin LANG=C.UTF-8 /usr/sbin/chroot "$root" /usr/bin/python3 -I -B /probe.py
