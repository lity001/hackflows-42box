# PineaCam Smart Cabinet

An O5 Harness extension for voice-guided cabinet inventory. The Windows PC hosts the shared HTTP API and SQLite database. MaixCAM runs the camera and O5 Harness, and the phone app reads and updates the same inventory over Wi-Fi.

## Interaction

1. Start an O5 Harness voice session with the board's session control.
2. Say whether this is an `in` (put away) or `out` (take out) operation. The box defaults to box 1.
3. For an `in` operation, the item held in the user's hand is the default target. O5 Harness recognizes and counts only the items involved in the current operation.
4. The agent asks only when the item or quantity is unclear. It checks existing inventory before an `out` operation and writes the update once the intent is clear.
5. The agent reports success only after the bridge returns `{"ok": true}`.

O5 Harness provides the voice conversation and live visual understanding. The bridge does not open the camera, so it can run alongside Harness without competing for the camera device.

## Cabinet API contract

The service implements the attached software-interface contract. Replace `<PC-IP>` with the PC's Wi-Fi IPv4 address:

- `GET http://<PC-IP>:8765/inventory?box=<number>` returns an array of `{box, name, quantity, time}`. Omit `box` to list all boxes.
- `POST http://<PC-IP>:8765/inventory` accepts `{box, status, name, quantity, time}`. `time` may be omitted; when omitted, the server supplies its local time.
- `status` is `in` or `out`; inventory is identified by `box + name`.
- O5 Harness calls `POST /inventory/query` and `POST /inventory/update`; these use the same inventory.
- `POST /doors/open` and `POST /doors/close` accept `{boxes: [1, 2]}` to queue one open or close command per requested door without changing inventory.
- `POST /serial/wait` accepts `serial_event_ids` and returns each door's UART reply result.
- `GET /health` checks server readiness.
- The PC database is `%LOCALAPPDATA%\\PineaCam\\inventory.db` on Windows. On Linux, set `CABINET_DB_PATH` or use `/var/lib/pineacam-cabinet/inventory.db`.

## Run the PC server

Connect the PC, MaixCAM, and phone to the same Wi-Fi network, then run this in PowerShell from the project directory:

```powershell
.\run_server.ps1
```

The script prints the PC's IPv4 addresses and starts the API on port `8765`. Use the address listed for the Wi-Fi adapter as `<PC-IP>`. Check readiness at `http://127.0.0.1:8765/health`.

If Windows Firewall blocks the connection, run this once in an elevated PowerShell window. The rule only permits devices on the local subnet:

```powershell
New-NetFirewallRule -DisplayName "PineaCam Cabinet API LAN" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8765 -RemoteAddress LocalSubnet -Profile Any
```

## Connect MaixCAM

Run the O5 configuration script on MaixCAM with the PC's Wi-Fi address:

```sh
CABINET_SERVER_URL=http://<PC-IP>:8765 python3 /root/pineacam-cabinet/configure_o5.py
```

The script updates the cabinet tool URLs in `/root/o5_config.json` while preserving unrelated settings and HTTP tools. Restart O5 Harness for the new URLs to take effect.

## ESP32 UART transport

Each successful inventory change is queued on the PC in the same transaction as the inventory update. MaixCAM polls the PC over Wi-Fi, sends each event to the ESP32 over UART, then acknowledges it to the PC.

Set `CABINET_SERVER_URL=http://<PC-IP>:8765` in `/root/pineacam-cabinet/.env` on MaixCAM. The serial systemd service reads this file. Stop the board-local inventory service so only the PC owns the database:

```sh
systemctl disable --now pineacam-cabinet-bridge.service
systemctl restart pineacam-cabinet-serial.service
```

The PC serial queue endpoints are `GET /serial/next` and `POST /serial/ack` and are intended for the MaixCAM transport.

MaixCAM sends one binary control frame for each queued change:

```text
FE EF | 01 | door number | motor | led | CRC-8
```

The control frames follow the ESP32 command table exactly:

```text
box 1 open:  FE EF 01 01 01 01 6F
box 1 close: FE EF 01 01 00 00 7D
box 2 open:  FE EF 01 02 01 01 D2
box 2 close: FE EF 01 02 00 00 C0
box 3 open:  FE EF 01 03 01 01 B9
box 3 close: FE EF 01 03 00 00 AB
box 4 open:  FE EF 01 04 01 01 AF
box 4 close: FE EF 01 04 00 00 BD
```

The fourth byte is the door number byte (`01`, `02`, `03`, or `04`); the literal text `box` is never sent. `01` is the control command, `motor=01` opens the selected door, `motor=00` closes/locks it, and `led=01` turns the box light on while opening (`00` turns it off while closing). Each inventory event sends the matching door's open frame and leaves closing to the cabinet workflow. CRC-8 uses polynomial `0x07`, initial value `0x00`, no reflection, and no final XOR.

The ESP32 acknowledgement table is also validated:

```text
FE EF AA | door number | motor | led | CRC-8
```

For requests to open or close multiple doors, the matching endpoint queues one event per door in the requested order. The serial service waits at least `CABINET_SERIAL_FRAME_INTERVAL` seconds (default `1`) after a frame before sending the next one. It requires a matching reply by default (`CABINET_SERIAL_REQUIRE_REPLY=1`), waiting up to `CABINET_SERIAL_REPLY_TIMEOUT_MS` (default `200` ms) and storing the reply hex with the event. Each event is sent once; a missing or mismatched reply marks that door failed without retrying its command.

After `cabinet_open_doors` or `cabinet_close_doors` returns event IDs, O5 passes the full ID array to `POST /serial/wait`. For a normal inventory operation, it passes the single event ID as a one-item array. Only a door result with `reply_received: true` allows the agent to confirm that door opened or closed. A timeout must be reported as no controller reply; it must not be reported as a completed door action.

The default UART is `/dev/ttyS2` at 115200 8N1, using MaixCAM2 pins B0 (UART2_TX, silk `U2T`) and B1 (UART2_RX, silk `U2R`). Set `CABINET_SERIAL_DEVICE=/dev/ttyS4` for UART4 (A21/A22) only when the ESP32 is wired there. `serial_spool.py` keeps queued events on the PC until the UART write succeeds and the PC acknowledges delivery.

The HTTP update response reports `serial: "queued"` until the frame is written to the UART.

## Safety behavior

- Outgoing updates must have positive integer box and quantity values, a non-empty item name, and a valid `in`/`out` status.
- An `out` update is rejected if it exceeds the recorded quantity; taking the last item removes the row.
- The bridge binds to loopback by default. `run_server.ps1` sets it to listen on the PC's network interfaces.
- The Linux systemd deployment remains available for a board-local setup; use the PC server instructions for shared phone and CAM access.
