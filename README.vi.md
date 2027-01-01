<div align="center">
  <a href="https://phone-harness.com?utm_source=github&utm_medium=readme&utm_campaign=header">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/logo-animated-dark.svg?v=6f742c0">
      <img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/logo-animated.svg?v=6f742c0" alt="phone-harness" width="560">
    </picture>
  </a>
  <br>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/tagline-dark.svg?v=6f742c0">
    <img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/tagline.svg?v=6f742c0" width="600" height="48" alt="Let your agent use your phone.">
  </picture>
</div>

---

<p>
  <a href="https://phone-harness.com/docs?utm_source=github&utm_medium=readme&utm_campaign=button-docs"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/button-docs-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/button-docs.svg?v=6f742c0" width="98" height="40" align="top" alt="Docs"></picture></a>
  <a href="https://phone-harness.com/dashboard?utm_source=github&utm_medium=readme&utm_campaign=button-cloud"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/button-cloud-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/button-cloud.svg?v=6f742c0" width="104" height="40" align="top" alt="Phone Harness Cloud"></picture></a>
  <a href="https://phone-harness.com/dashboard?utm_source=github&utm_medium=readme&utm_campaign=callout"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/callout-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/callout.svg?v=6f742c0" width="230" height="40" align="top" alt="Try your own cloud Android phone for free!"></picture></a>
  <a href="https://discord.gg/HHuVTPVRc4"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-discord-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-discord.svg?v=6f742c0" width="32" height="40" align="right" alt="Discord"></picture></a><a href="https://www.linkedin.com/company/phone-harness"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-linkedin-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-linkedin.svg?v=6f742c0" width="32" height="40" align="right" alt="LinkedIn"></picture></a><a href="https://github.com/phone-harness/phone-harness"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-github-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-github.svg?v=6f742c0" width="32" height="40" align="right" alt="GitHub"></picture></a><a href="https://x.com/phone_harness"><picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-x-dark.svg?v=6f742c0"><img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/icon-x.svg?v=6f742c0" width="32" height="40" align="right" alt="X"></picture></a>
</p>

---

[English](README.md) | Tiếng Việt

Cho phép Claude Code, Codex, hoặc bất kỳ agent nào dùng chiếc điện thoại thật
của bạn. Agent có thể cuộn, chạm, gõ và đọc điện thoại của bạn mà không cần
jailbreak, không cần Xcode, và không cài gì lên điện thoại.

> **iPhone của bạn** trên Mac, Windows hoặc Linux. Windows và Linux dùng BetterMirroring (thử nghiệm). <br/>
> **Android** qua adb từ macOS, Linux hoặc Windows <br/>
> Điện thoại **Phone Harness Cloud**: một chiếc Android qua adb, hoặc một chiếc iPhone qua HTTPS

```
  ● agent: wants to open Weather
  │
  ● find_text("Weather") → (400, 468)
  │
  ● tap(400, 468) → reads the screen → forecast is up
  ✓ done
```

Dùng thử [Phone Harness Cloud](https://phone-harness.com/dashboard?utm_source=github&utm_medium=readme&utm_campaign=cloud) → iPhone và Android được lưu trữ sẵn với tính năng tàng hình, số điện thoại thật, 2FA và số lượng thiết bị không giới hạn

Dùng thử [<img src="https://raw.githubusercontent.com/phone-harness/phone-harness/main/integrations/BetterMirroring/mac/icon.svg" width="24" align="absmiddle" alt=""> **BetterMirroring**](#bettermirroring) → Phản chiếu và điều khiển iPhone của chính bạn trên Mac, Windows hoặc Linux.

Bắt đầu bằng cách gửi [lời nhắc cài đặt](https://phone-harness.com?utm_source=github&utm_medium=readme&utm_campaign=setup-prompt) cho
coding agent của bạn.

## Demo

**Task:** "Buy me a Waymo to Delah Coffee from my current location."

<img src="https://raw.githubusercontent.com/phone-harness/media/main/phone-harness/demo-waymo.gif?v=6f742c0" width="100%" alt="An agent orders a Waymo to Delah Coffee on a real iPhone through phone-harness">

## Cài đặt

Đối với CLI, hãy gửi lời nhắc cài đặt này cho agent của bạn (Claude Code, Codex, Grok Bot và nhiều nữa):

```text
Install or upgrade phone-harness to the latest stable version with uv using Python 3.12, register the skill from `phone-harness skill`, then read https://github.com/phone-harness/phone-harness/blob/main/onboarding.md and walk me through it. Follow https://github.com/phone-harness/phone-harness/blob/main/install.md if setup or connection fails.
```

Chọn **iPhone của chính bạn** trên Mac, Windows hoặc Linux. Trên Windows và Linux,
agent sẽ hỏi trước khi tải xuống và khởi động BetterMirroring. Trên Mac,
agent dùng iPhone Mirroring của Apple và đề nghị BetterMirroring để
điều khiển thủ công. Bạn có thể bỏ qua việc tải xuống đó.

| Điện thoại | Cần có |
| --- | --- |
| **iPhone trên Mac** | macOS 15+, iPhone Mirroring đã ghép nối với iPhone chạy iOS 18+, quyền Accessibility và Screen Recording |
| **iPhone trên Windows** (thử nghiệm) | [BetterMirroring cho Windows](integrations/BetterMirroring/windows/README.md), hỗ trợ thiết bị ngoại vi Bluetooth LE, Windows OCR và Zoom ở mức 1× |
| **iPhone trên Linux** (thử nghiệm) | [BetterMirroring cho Linux](integrations/BetterMirroring/linux/README.md), AirPlay trên mạng LAN đáng tin cậy, hỗ trợ thiết bị ngoại vi BlueZ LE và Zoom ở mức 1× |
| **Android** | adb và USB debugging, trên macOS, Linux hoặc Windows |
| **Cloud Android / iPhone** | Tài khoản [Phone Harness Cloud](https://phone-harness.com/dashboard?utm_source=github&utm_medium=readme&utm_campaign=setup-table); cloud Android còn cần thêm adb |

Đối với iPhone cá nhân, hãy chạy `phone-harness doctor ios` sau khi chọn
điện thoại. Trên Windows và Linux, lần kiểm tra đầu tiên có thể tải xuống các gói phụ thuộc.
Xem [install.vi.md](install.vi.md) và [setup/](setup/) để biết chi tiết.

**MCP:** thêm `https://mcp.phone-harness.com/mcp` vào bất kỳ MCP client nào ([hướng dẫn cài đặt](https://github.com/phone-harness/mcp)). Hiện chỉ hỗ trợ Cloud Android và iPhone.

**Hermes Agent:** `hermes plugins install phone-harness/phone-harness/integrations/hermes`. Xem [integrations/hermes](integrations/hermes/README.vi.md).

**OpenClaw:** `openclaw plugins install clawhub:phone-harness`. Xem [integrations/openclaw](integrations/openclaw/README.vi.md).

## BetterMirroring

<div align="center">

[<img src="https://raw.githubusercontent.com/phone-harness/phone-harness/b06512f6a49460ed9ea6bd89d9bac3fe7a3e7dc4/assets/bettermirroring/download-macos.svg" width="22%" height="48" alt="Download BetterMirroring for macOS">](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring.dmg)&nbsp;
[<img src="https://raw.githubusercontent.com/phone-harness/phone-harness/b06512f6a49460ed9ea6bd89d9bac3fe7a3e7dc4/assets/bettermirroring/download-windows.svg" width="22%" height="48" alt="Download BetterMirroring for Windows">](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring-Setup.exe)&nbsp;
[<img src="https://raw.githubusercontent.com/phone-harness/phone-harness/b06512f6a49460ed9ea6bd89d9bac3fe7a3e7dc4/assets/bettermirroring/download-linux.svg" width="22%" height="48" alt="Download BetterMirroring for Linux">](https://github.com/phone-harness/phone-harness/releases/latest/download/BetterMirroring.AppImage)

</div>

<p align="center">
  Phản chiếu iPhone của bạn qua AirPlay. <strong>Nhấp, vuốt và gõ</strong> qua Bluetooth.<br>
  Không cần Developer Mode hay ứng dụng trên iPhone.
</p>

<p align="center">
  <a href="integrations/BetterMirroring/README.md#downloads">
    <img src="https://raw.githubusercontent.com/phone-harness/phone-harness/50724148f615ecbee990e7bd3d0200eb8812641c/assets/bettermirroring.svg" width="100%" alt="An iPhone mirrors Weather to a laptop over AirPlay. A click on the laptop travels back to the iPhone over Bluetooth.">
  </a>
</p>

[Cài đặt BetterMirroring](integrations/BetterMirroring/README.md#install) trên máy Mac Apple Silicon hoặc Windows và Linux x64.
Windows cần Chrome. Linux cần Chromium hoặc Chrome.
[Build từ mã nguồn](integrations/BetterMirroring/release/README.md)

Mac và Windows hỗ trợ nhiều iPhone trong các tab hoặc dạng lưới. Linux hỗ trợ một chiếc.
Ứng dụng trên Mac cũng mở được [điện thoại đám mây](integrations/BetterMirroring/mac/README.md#cloud-phones).
Các bản build cho Windows và Linux đang ở giai đoạn thử nghiệm. [Khả dụng tại EU và trên Linux](integrations/BetterMirroring/README.md#availability)

## Cách dùng

```bash
phone-harness <<'PY'
open_app("Notes")
tap_text("New Note")
type_text("hello from the harness")
print([o["text"] for o in screen()][:10])
PY
```

Các helper được nhập sẵn; [helpers.py](src/phone_harness/helpers.py) có danh sách đầy đủ. Agent lưu các helper của riêng nó trong `~/.phone-harness/agent-workspace`.

## Phone Harness Cloud

Không có điện thoại trên bàn, hoặc cần nhiều hơn một chiếc? [Phone Harness Cloud](https://phone-harness.com/dashboard?utm_source=github&utm_medium=readme&utm_campaign=cloud-section) lưu trữ chúng cho bạn:

- **Điện thoại Android** theo yêu cầu: một chiếc mới cho mỗi phiên, hoặc một chiếc đã lưu giữ nguyên ứng dụng và thông tin đăng nhập.
- **iPhone thật chuyên dụng**, điều khiển qua HTTPS từ bất kỳ hệ điều hành nào.
- **Xem trực tiếp** điện thoại trong trình duyệt trong khi agent làm việc.

```bash
phone-harness cloud login            # once: approve in your browser
phone-harness cloud ls               # phones on the account, and any live session
phone-harness cloud start            # cloud.phone if set, else a temporary Android; 15 min (--for 90s, 15m)
phone-harness cloud start ios        # the account's iPhone, when only one is listed
phone-harness <<'PY'
print(screenshot())
PY
phone-harness cloud stop             # ends the session; a saved Android is written back
```

Cùng những helper đó điều khiển một chiếc điện thoại đám mây: Android qua adb,
iPhone qua HTTPS. `cloud start` nhận tên hoặc id của điện thoại từ `cloud ls`,
hoặc `ios` / `android`; nếu không chỉ định, nó khởi động một chiếc Android tạm
thời. `phone-harness cloud` liệt kê mọi lệnh.

Tài khoản chưa có cloud iPhone nào, hoặc cần thêm? Hãy đặt trước với khoản đặt
cọc hoàn lại $20 cho mỗi điện thoại. Lệnh sẽ in ra một báo giá — con số đó là
con số chính thức — và một liên kết Stripe Checkout. Bạn thanh toán trong trình
duyệt, và chính khoản thanh toán đó giữ chỗ của bạn trong hàng đợi, theo thứ tự
đặt cọc; CLI không bao giờ thanh toán thay bạn.

```bash
phone-harness cloud reserve --type iphone --plan monthly --qty 2 \
  --use-case "Testing our app on real iPhones" --open
phone-harness cloud reservations             # status, place in the queue, deposit, when it was paid
phone-harness cloud reservations cancel ID   # leave the queue; the deposit still held goes back to the card that paid
```

`--type` là `iphone` hoặc `iphone-esim`, và `--plan` là `monthly` hoặc `annual`. Đặt trước chỉ dành cho iPhone (có hoặc không có eSIM). Các giả lập Cloud Android thuộc gói $20 và không cần đặt trước. Gói bắt đầu khi điện thoại được bàn giao; khoản đặt cọc được trừ vào hóa đơn đầu tiên và từ đó không còn được hoàn lại. Một tài khoản có thể có năm lượt đặt trước chưa thanh toán mỗi giờ, và hủy một lượt không giải phóng một chỗ.

Một chiếc cloud iPhone cũng có thể gửi và nhận iMessage: chỉ iMessage, không có SMS. Phone Harness bật tính năng này cho từng điện thoại theo yêu cầu, miễn phí. Người nhận thấy tin nhắn đến từ số điện thoại của máy khi máy có eSIM, và nếu không thì từ địa chỉ email của Apple Account của máy.

```bash
phone-harness cloud imessage request                  # ask for iMessage on the account's iPhone
phone-harness cloud imessage setup                    # once it is on: pair the phone, once
phone-harness cloud imessage send ios +14155550123 "On my way"
phone-harness cloud imessage list                     # what it sent and received, newest first
phone-harness cloud imessage watch                    # each text that arrives, as one line of JSON
```

Để nhận tin nhắn, không cần lưu trữ máy chủ nào: `watch` in mỗi tin nhắn đến, một lần duy nhất, dưới dạng một dòng JSON trên stdout, và không gì khác (ghi chú và lỗi đi tới stderr). Mỗi lần đọc chờ trên API cho đến khi một tin nhắn đến. `watch` là `list --follow --json`, và `phone-harness imessage watch` là dạng viết tắt của `phone-harness cloud imessage watch`. Nó chạy cho đến khi nhấn Ctrl-C, hoặc cho đến khi chương trình đọc nó biến mất:

```bash
phone-harness imessage watch | head -n 1      # wait for the next text, print it, and end
```

Một script đọc các tin nhắn theo từng dòng:

```python
import json, subprocess

watch = subprocess.Popen(["phone-harness", "cloud", "imessage", "watch"], stdout=subprocess.PIPE, text=True)
for line in watch.stdout:               # one new message a line, as it arrives
    message = json.loads(line)
    print(message["from"], message["text"])
```

`list --follow` chờ tin nhắn mới theo cùng cách và in mỗi tin một lần, ngay khi nó đến, dưới dạng bảng; với `--json`, stdout là JSON Lines, như từ `watch`.

## Cách hoạt động

Mọi điện thoại đều đứng sau cùng một bộ helper, nên một script viết cho chiếc này chạy được trên các chiếc khác.

- **iPhone trên Mac:** chụp cửa sổ iPhone Mirroring, đọc bằng Vision OCR của Apple, và gửi các thao tác chạm, vuốt và gõ dưới dạng sự kiện đầu vào.
- **iPhone trên Windows:** đọc Screen Mirroring bằng Windows OCR và gửi thao tác chạm cùng nhập liệu bàn phím qua Bluetooth. Cùng một lựa chọn `ios` sẽ tự động chọn bộ thu.
- **iPhone trên Linux** dùng Screen Mirroring, OCR tiếng Anh cục bộ và BlueZ. Chọn `ios` cho một phiên CLI cục bộ đang hoạt động. Android vẫn là mặc định.
- **Android:** adb cho ảnh chụp màn hình và thao tác nhập, cây accessibility cho văn bản. USB hoặc Wi-Fi.
- **Cloud Android:** giống Android, qua adb tới một điện thoại được lưu trữ.
- **Cloud iPhone:** các thao tác qua HTTPS.

`phone-harness config set platform ios|android` chọn điện thoại mặc định. `phone-harness update` nâng cấp CLI, và in một dòng khi có phiên bản mới (`PHONE_HARNESS_NO_UPDATE_CHECK=1` tắt thông báo đó).

## Giới hạn

- Mở khóa iPhone sẽ tạm dừng mirroring; một chiếc Android khóa bằng PIN cần người dùng xử lý.
- OCR chỉ thấy văn bản, không thấy biểu tượng. Các nút điều khiển không có nhãn cần ảnh chụp màn hình và một
  mô hình có khả năng nhìn.
- Không hỗ trợ đa điểm chạm, không hỗ trợ các luồng camera hay Face ID. Video có DRM sẽ hiển thị màu đen.
- Kết nối điện thoại luôn là việc của người dùng.

## Tài trợ

phone-harness miễn phí và được duy trì trong thời gian rảnh của tôi.
[Tài trợ](https://github.com/sponsors/ShawnPana) giúp nó tiếp tục như vậy.
