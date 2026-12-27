import os
import socket
import sys
import time

url = "http://127.0.0.1:8783/v19/signals"


def listening():
    sock = socket.socket()
    sock.settimeout(1)
    try:
        sock.connect(("127.0.0.1", 8783))
        return True
    except OSError:
        return False
    finally:
        sock.close()


for _ in range(45):
    if listening():
        print("Opening the signals page.")
        os.startfile(url)
        sys.exit(0)
    time.sleep(1)
print("The server did not answer. Leave the ZEUS Server window open and read the last line.")
print(url)
sys.exit(1)
