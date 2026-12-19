# PineaCam Smart Cabinet

An O5 Harness extension for voice-guided cabinet inventory. The Windows PC hosts the shared HTTP API and SQLite database. MaixCAM runs the camera and O5 Harness, and the phone app reads and updates the same inventory over Wi-Fi.

## Interaction

Start every sentence you want the agent to handle with `松果仔`. Sentences without this wake word are ignored, including later sentences in the same utterance.

1. Start an O5 Harness voice session with the board's session control.
2. Say whether this is an `in` (put away) or `out` (take out) operation.
3. Before allowing an item to be placed or removed, the agent visually counts the contents of the opened box and compares them with the shared inventory. It pauses for clarification if the view is unclear or the counts disagree.
4. For an `in` operation, the item held in the user's hand is the default target. The agent checks all boxes, opens the matching box when the item already exists, or selects the first empty box when it does not; it records only the newly placed quantity.
5. For an `out` operation, the agent counts only target items visibly removed from the opened box, closes the door, and decrements the shared inventory by that observed quantity. The phone app reads that same shared inventory and refreshes it automatically while open.
6. A manual door-open request reports the visible contents without changing inventory. The agent reports success only after the bridge returns `{"ok": true}`.

O5 Harness provides the voice conversation and live visual understanding. The bridge does not open the camera, so it can run alongside Harness without competing for the camera device.

## MindBox modes

- **家庭生活:** Search by item name, appearance, use, or recorded notes, and review stock history. Searches do not control doors.
- **创客工作台:** Record and search confirmed models, specifications, and projects in the same item archive. Ambiguous matches remain separate.
- **家庭学习:** Create a focus task with a user-provided quiz. A visually confirmed deposit starts the timer. A recorded early removal from the bound box interrupts the task. Passing the quiz makes the optional reward available; an explicit claim queues at most one door command.
- **自动关门:** After the complete open command is written to UART, the PC queues a close command for 10 seconds later. The serial service does not read ESP32 reply frames. A manual close or a newer door command cancels the pending timer.

See [MindBox API v1](MindBox-接口.md) for the request formats. Run `py -3 -m unittest -v test_mindbox` for local HTTP regression tests; they use a temporary SQLite database and do not talk to any device.

When updating an existing installation, stop the old PC bridge, then run `run_server.ps1` from the new project directory. It uses the same `%LOCALAPPDATA%\PineaCam\inventory.db` and port `8765`. Reopen O5 Harness after updating its tool configuration, and update the Android app without changing its saved server address. No Bluetooth or UART changes are required.

## Cabinet API contract

The service implements the attached software-interface contract. Replace `<PC-IP>` with the PC's Wi-Fi IPv4 address:

- `GET http://<PC-IP>:8765/inventory?box=<number>` returns an array of `{box, name, quantity, time}`. Omit `box` to list all boxes.
- `POST http://<PC-IP>:8765/inventory` accepts `{box, status, name, quantity, time, open_door}`. `time` may be omitted; when omitted, the server supplies its local time. `open_door` defaults to `true`; set it to `false` when a workflow already opened the door and will close it separately.
- `status` is `in` or `out`; inventory is identified by `box + name`.
- O5 Harness calls `POST /inventory/query` and `POST /inventory/update`; these use the same inventory.
- `POST /doors/open` and `POST /doors/close` accept `{boxes: [1, 2]}` to queue one open or close command per requested door without changing inventory.
- A fully written open command schedules one automatic close command 10 seconds later. A newer open or a manual close for that cabinet cancels the pending automatic close; the close still travels through the normal UART queue.
- `POST /serial/wait` accepts `serial_event_ids` and returns whether each UART command was fully sent.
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

Each successful inventory change with `open_door:true` is queued on the PC in the same transaction as the inventory update. MaixCAM polls the PC over Wi-Fi, sends each event to the ESP32 over UART, then acknowledges it to the PC. A workflow that already controls the door can set `open_door:false` so the inventory write does not enqueue another open frame.

Set `CABINET_SERVER_URL=http://<PC-IP>:8765` in `/root/pineacam-cabinet/.env` on MaixCAM. The serial systemd service reads this file:

```sh
systemctl restart pineacam-cabinet-serial.service
```

Keep the existing `pineacam-cabinet-bridge.service` enabled; O5's cabinet HTTP tools and the phone app use the PC URL, while the board-local bridge remains available at its existing loopback URL. The PC is the shared inventory and queue used by the phone and UART transport. The PC serial queue endpoints are `GET /serial/next` and `POST /serial/ack` and are intended for the MaixCAM transport.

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

For requests to open or close multiple doors, the matching endpoint queues one event per door in the requested order. The serial service waits at least `CABINET_SERIAL_FRAME_INTERVAL` seconds (default `1`) after a frame before sending the next one. It does not read or process ESP32 reply frames. Each event is sent once; a UART write failure marks that event failed without retrying its command.

After `cabinet_open_doors` or `cabinet_close_doors` returns event IDs, O5 passes the full ID array to `POST /serial/wait`. For a normal inventory operation with `open_door:true`, it passes the single event ID as a one-item array; an update with `open_door:false` has no serial event to wait for. `command_sent: true` confirms that the complete UART frame was written; it does not confirm the physical door state. O5 must check the live camera view before telling the user that a door is open or closed. A pending or failed result must not be reported as a completed send.

The default UART is `/dev/ttyS2` at 115200 8N1, using MaixCAM2 pins B0 (UART2_TX, silk `U2T`) and B1 (UART2_RX, silk `U2R`). Set `CABINET_SERIAL_DEVICE=/dev/ttyS4` for UART4 (A21/A22) only when the ESP32 is wired there. `serial_spool.py` keeps queued events on the PC until the UART write succeeds and the PC acknowledges delivery.

The HTTP update response reports `serial: "queued"` until the frame is written to the UART, or `serial: "not_queued"` when `open_door:false`. After a complete open frame is written, the PC queues a close frame for 10 seconds later. A newer door command for that box can cancel an unsent automatic close.

## Safety behavior

- Outgoing updates must have positive integer box and quantity values, a non-empty item name, and a valid `in`/`out` status.
- An `out` update is rejected if it exceeds the recorded quantity; taking the last item removes the row.
- The bridge binds to loopback by default. `run_server.ps1` sets it to listen on the PC's network interfaces.
- The Linux systemd deployment remains available for a board-local setup; use the PC server instructions for shared phone and CAM access.
