import signal
import socket
import time

import dbus


bus = dbus.SystemBus()
service = "org.freedesktop.Avahi"
server = dbus.Interface(bus.get_object(service, "/"), f"{service}.Server")
group = dbus.Interface(bus.get_object(service, server.EntryGroupNew()), f"{service}.EntryGroup")
interface = socket.if_nametoindex("wlan0")
group.AddService(interface, 0, 0, "141 Vision", "_https._tcp", "local", "", 8443,
                 dbus.Array([dbus.ByteArray(b"path=/")], signature="ay"))
group.Commit()
time.sleep(1)
if group.GetState() != 2:
    raise RuntimeError(f"Avahi service registration did not establish: {group.GetState()}")
print(server.GetHostNameFqdn(), flush=True)
signal.pause()
