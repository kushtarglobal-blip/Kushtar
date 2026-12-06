---
name: wifi
description: Home Wi-Fi checkup. Measures internet speed, Wi-Fi band/channel/signal and neighbor overlap, background traffic and devices on the network, then reports numbers first and proposes fixes one at a time. Use when the user says "check my Wi-Fi", "internet is slow", "run the Wi-Fi agent", or for the weekly re-check. Must run on the user's own computer, not a cloud container.
---

# Wi-Fi agent

Files in this folder (`.claude/skills/wifi/`):
- `config.json`: the speed the user pays for, their own network names, known devices. Kept local (gitignored).
- `history.jsonl`: one JSON line per run. Kept local (gitignored).
- `screenshots/`: "before" screenshots of settings pages taken before any change.

## Ground rules

1. **Measure first, change nothing.** A check run only reads. No setting is changed during a check.
2. **Run on the user's computer.** If you're in a cloud container or VM (e.g. `/root/.ccr` exists, there's no Wi-Fi interface, or `nmcli`/`system_profiler`/`netsh` reports no wireless device), stop measuring. Say the numbers would describe a datacenter, not the user's Wi-Fi, and ask them to run the skill from Claude Code on their own machine.
3. **If a command fails**, say which command failed and the error in one line, record it under `errors` in the log, and go on to the next step. Never stop the whole run for one failure.
4. **Never ask for the router password, and never store it.** The user types it into the router page themselves.
5. **Fixes only after the user says "yes"**, one fix at a time, each preceded by a screenshot of the current settings.

Detect the OS first (`uname -s`; on Windows use PowerShell `$env:OS`) and use the matching commands below.

## Step 0. Paid speed (ask, don't wait)

If `config.json` has `paid_download_mbps: null`, ask once: "What download/upload speed do you pay your provider for (Mbit/s)?" Then **carry on measuring without waiting**. When the answer comes in, write it to `config.json` (`paid_download_mbps`, `paid_upload_mbps`) and add the "% of paid speed" line to the report.

## Step 1. Speed: 3 runs, report the median

- **macOS:** `networkQuality -c` 3 times. Parse the JSON: `dl_throughput` / `ul_throughput` are bit/s → ÷ 10^6 = Mbit/s. Also keep `responsiveness` (RPM) and `base_rtt` if present.
- **Windows:** 3 times:
  `curl.exe -o NUL -s -w "%{speed_download}" "https://speed.cloudflare.com/__down?bytes=50000000"`
  The output is bytes/s → × 8 ÷ 10^6 = Mbit/s.
- **Linux:** same as Windows with `-o /dev/null` and `curl` instead of `curl.exe`.

Report the **median** of the 3 (download, and upload where available), with min and max beside it. If `paid_download_mbps` is known, show median ÷ paid as a %.

## Step 2. Wi-Fi radio

- **macOS:** `system_profiler SPAirPortDataType` (current network + "Other Local Wi-Fi Networks").
- **Windows:** `netsh wlan show interfaces` (current link) and `netsh wlan show networks mode=bssid` (neighbors).
- **Linux:** `nmcli -f IN-USE,SSID,BSSID,CHAN,FREQ,RATE,SIGNAL,SECURITY dev wifi` (`iw dev <if> link` for width, if available).

For the current connection, record: **band** (2.4 / 5 / 6 GHz), **channel**, **channel width** (20/40/80/160 MHz), **signal** (dBm, or % on Windows/Linux), **noise** and **link rate** if shown.

Signal guide: ≥ -60 dBm (≥ 70%) good · -60 to -70 dBm fair · < -70 dBm (< 50%) weak.

### Neighbors on overlapping channels, counting width

Turn every network (yours and neighbors') into a frequency range and count the ones that overlap yours:
- 2.4 GHz: center = 2407 + 5 × channel MHz (channel 14 = 2484). A 20 MHz network covers center ± 10 MHz; a 40 MHz one covers 40 MHz on the side of its secondary channel. Example: channels 1 and 4 overlap, 1 and 6 don't.
- 5 GHz: center = 5000 + 5 × channel. 6 GHz: center = 5950 + 5 × channel. Range = the full block for its width (e.g. 80 MHz on ch 36 covers 36–48, i.e. 5170–5250 MHz). If only the primary channel is reported, take the standard 40/80/160 block that contains it.
- Two networks overlap if their ranges intersect. Report: total neighbors seen, how many overlap, how many are strong (≥ -70 dBm or ≥ 50%), and which channel in the same band has the fewest strong overlaps.

If SSIDs are hidden or there are several similar names, **ask the user which one(s) are theirs** (e.g. a mesh or extender) and save the answer to `config.json` → `my_networks`. Don't count the user's own access points as neighbors.

## Step 3. Background traffic

- **macOS:** `nettop -P -L 2 -s 10 -x` takes two snapshots 10 s apart. For each process, **second snapshot minus first** for bytes_in / bytes_out, ÷ 10 = bytes/s.
- **Windows:** `Get-Counter '\Process(*)\IO Data Bytes/sec'` (PowerShell). This counts disk I/O too, so name it as an upper bound.
- **Linux:** `ss -tp`: list processes with established connections (no byte rates; say so).

Report the top 5 processes by traffic and flag any using more than 1 Mbit/s (cloud sync, updates, streaming, backups) while the speed test ran.

## Step 4. Devices on the network

1. Find the router (default gateway): `netstat -rn` (macOS/Linux, the `default`/`0.0.0.0` line) or `route print` (Windows, `0.0.0.0` line).
2. List neighbors: `arp -a`.
3. Label each entry:
   - **router**: the gateway IP.
   - **this computer**: matches this machine's own IP/MAC (`ifconfig` / `ip addr` / `ipconfig /all`).
   - **known**: in `config.json` → `known_devices` (MAC → name).
   - **private-MAC device (phone or laptop)**: the MAC is locally administered, meaning the second hex digit is 2, 6, A or E (e.g. `x2:`, `xA:`). Phones and laptops use these random MACs.
   - **unknown**: anything else. Ask the user if they recognize it, and save names they give to `known_devices`.
   - Ignore broadcast/multicast (`ff:ff:…`, `01:00:5e:…`, `33:33:…`).

## Step 5. Report

**Numbers first**, in one short table:

| Metric | Value |
|---|---|
| Download (median of 3) | … Mbit/s (min–max), …% of paid |
| Upload (median of 3) | … |
| Latency / responsiveness | … |
| Band / channel / width | … |
| Signal | … dBm (good/fair/weak) |
| Overlapping neighbors | … of … (… strong) |
| Background traffic | top process … Mbit/s |
| Devices | … total: router, this computer, … private-MAC, … unknown |
| Failed commands | … |

**Then the fixes**, most impact first. For each fix give:
- **What**: the change, e.g. "move 2.4 GHz from channel 6 to channel 1".
- **Why**: the number above that points to it.
- **Risk**: what could go wrong, e.g. "devices drop off for ~30 s while the router restarts".
- **How to undo**: the exact setting to put back (the old value is in the screenshot).

Typical fixes: change to a less crowded channel; narrow the width on a crowded 2.4 GHz band (40 → 20 MHz); prefer 5/6 GHz when the signal allows; move the router/computer when the signal is weak; pause heavy background sync; call the provider when wired-equivalent speed stays well below the paid speed; check unknown devices.

## Step 6. Applying a fix (only after "yes")

1. Make one fix per "yes". Never batch them.
2. Before changing anything, open the settings page and **take a screenshot of the current settings**. Save it to `screenshots/<date>-<fix>.png` (macOS `screencapture -i`, Windows Snipping Tool `Win+Shift+S`, Linux `gnome-screenshot -a`, or a browser-tool screenshot).
3. If the router admin page needs a login, tell the user to type the password themselves. Don't ask for it, read it, log it or save it.
4. After the change, re-run Step 1 and Step 2 only and show before → after. If it got worse, offer to undo using the screenshot.

## Step 7. Log every run

Append one line to `history.jsonl`:

```json
{"ts":"2026-12-06T09:00:00Z","os":"macOS","kind":"check|weekly|after-fix","download_mbps":{"median":0,"min":0,"max":0},"upload_mbps":{"median":0},"rpm":null,"paid_download_mbps":null,"band":"5","channel":36,"width_mhz":80,"signal_dbm":-58,"overlap":{"total":0,"overlapping":0,"strong":0},"top_bg":[{"proc":"","mbps":0}],"devices":{"total":0,"unknown":0,"private_mac":0},"fix_applied":null,"errors":[]}
```

## Weekly re-check

Re-run Steps 1–4 once a week (`kind: "weekly"`), quietly. Compare with the **baseline**, which is the median of the last 4 runs in `history.jsonl` (or all runs if there are fewer). **Message the user only if something is ≥ 20% worse**: download or upload median down ≥ 20%, latency up ≥ 20% / RPM down ≥ 20%, or signal 20% weaker (in % terms, or ≥ 6 dB). Otherwise just log the run and say nothing.

The weekly run has to run on the user's computer too (e.g. a scheduled task in the Claude desktop app or a local cron job running Claude Code with this skill). A cloud scheduled task would measure the cloud network.
