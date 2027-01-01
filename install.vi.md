# Cài đặt phone-harness

Để thiết lập lần đầu, hãy làm theo [onboarding.vi.md](onboarding.vi.md).
Việc sử dụng hằng ngày là `phone-harness skill`. Nó hoạt động với một chiếc **iPhone**
qua iPhone Mirroring trên Mac hoặc BetterMirroring trên Windows hoặc Linux, một chiếc **Android** qua adb (USB hoặc
Wi‑Fi), hoặc một điện thoại từ Phone Harness Cloud — một chiếc Android qua adb, hoặc một
chiếc iPhone mà các helper điều khiển qua HTTPS (`phone-harness cloud start` với tên
của điện thoại đó lấy từ `cloud ls`). Dù cách nào cũng dùng cùng một bộ helper; bạn chọn một
mặc định và có thể chuyển đổi theo từng lần gọi. Đọc văn bản trên màn hình là `screen()`;
tên và chữ ký của các helper nằm trong skill (`SKILL.md`, được in ra bởi
`phone-harness skill`).

## Máy này chạy được chế độ nào?

| Chế độ | Cần có | Chi tiết |
| --- | --- | --- |
| iPhone cá nhân trên Mac | macOS 15+, iPhone Mirroring đã ghép nối (iOS 18+), Accessibility + Screen Recording cho ứng dụng chạy Python | [setup/ios.md](setup/ios.md) |
| iPhone cá nhân trên Windows (thử nghiệm) | Hỗ trợ thiết bị ngoại vi Bluetooth LE, Windows OCR, Screen Mirroring, Accessibility Zoom bật ở mức 1× | [Thiết lập Windows](integrations/BetterMirroring/windows/README.md#connect-for-cli-use) |
| iPhone cá nhân trên Linux (thử nghiệm) | Hỗ trợ thiết bị ngoại vi BlueZ LE, OCR tiếng Anh cục bộ, Screen Mirroring, Accessibility Zoom ở mức 1× | [Thiết lập Linux](integrations/BetterMirroring/linux/README.md#cli-access) |
| Android trên bàn | macOS, Linux hoặc Windows; adb; USB hoặc Wireless debugging | [setup/android.md](setup/android.md) |
| Cloud iPhone | Chỉ HTTPS; một tài khoản đã đăng nhập | [setup/cloud.md](setup/cloud.md) |
| Cloud Android | HTTPS, adb, và kết nối TCP ra tới cổng adb của điện thoại | [setup/cloud.md](setup/cloud.md) |
| Không cài được gì cả | một HTTP client | [setup/api.md](setup/api.md) |

Điện thoại đám mây là một lựa chọn cho người dùng không có điện thoại cục bộ.

## Cài đặt nhanh

```bash
uv tool install --python 3.12 --upgrade --force phone-harness
```

Cần [uv](https://docs.astral.sh/uv/) và Python 3.12. Bản thân gói chấp nhận
Python 3.10 trở lên. iPhone cá nhân hoạt động trên Mac, Windows và Linux. Một chiếc cloud
iPhone (mục iOS trong danh mục của `cloud start`) được điều khiển qua HTTPS từ
bất kỳ hệ điều hành nào. **Android hoạt động trên macOS, Linux và Windows** và là mặc định
khi không dùng Mac.

Kiểm tra `phone-harness --version` trong shell của agent. Nếu không tìm thấy,
hãy kiểm tra xem thư mục công cụ của uv có nằm trên PATH không. Đăng ký skill từ
`phone-harness skill` trong cùng bản cài đặt đó.

```bash
# Codex
mkdir -p ${CODEX_HOME:-$HOME/.codex}/skills/phone-harness && phone-harness skill > ${CODEX_HOME:-$HOME/.codex}/skills/phone-harness/SKILL.md
```

Đối với Codex trong Windows PowerShell, hãy tạo thư mục skill nếu cần.
Lưu đầu ra của `phone-harness skill` dưới dạng UTF-8 trong
`$HOME\.codex\skills\phone-harness\SKILL.md`, dùng `$env:CODEX_HOME` thay
cho `$HOME\.codex` nếu biến đó được đặt.

Đối với Claude Code và các agent khác, đăng ký một skill tên phone-harness với
cùng nội dung đó và một câu kích hoạt ngắn như "Use this when the task needs
the user's phone."

Quay lại [lựa chọn điện thoại](onboarding.vi.md#1-chọn-một-chiếc-điện-thoại) trước khi chẩn đoán.
Đối với iPhone cá nhân, hãy [thiết lập kết nối](#iphone) trước. Hãy hỏi trước khi
tải xuống BetterMirroring hoặc chạy chẩn đoán bộ thu. Trên Windows
và Linux, lần kiểm tra `doctor ios` đầu tiên có thể cài đặt các gói phụ thuộc.

Đối với các script điện thoại cá nhân, đặt `PHONE_HARNESS_PLATFORM=ios` hoặc
`PHONE_HARNESS_PLATFORM=android` chỉ cho tiến trình đó. Xác nhận mục tiêu
adb dự định nếu một chiếc cloud Android đang được gắn. Dùng [kiểm tra chỉ đọc](onboarding.vi.md#4-kiểm-tra)
trên điện thoại đã chọn. Trong PowerShell, hãy chuyển script Python qua pipe tới CLI đã chọn
thay vì dùng heredoc của Bash.

- Các helper bạn thêm vào nằm trong `~/.phone-harness/agent-workspace`, bên ngoài
  bản cài đặt, nên nâng cấp không xóa chúng. Khi `~/.phone-harness` là một
  bản git checkout, chúng nằm trong
  `~/.local/share/phone-harness/agent-workspace` (`XDG_DATA_HOME` nếu biến đó
  được đặt). Các đường dẫn này giống nhau trên mọi hệ điều hành. `PH_AGENT_WORKSPACE`
  ghi đè các đường dẫn này. Lần chạy đầu tiên sao chép các mặc định đóng gói sẵn khi
  thư mục đó chưa tồn tại. Một workspace đã có sẽ được giữ nguyên,
  kể cả một `agent_helpers.py` tùy chỉnh. Muốn có lại mặc định mới, hãy xóa
  thư mục workspace; nó sẽ được tạo lại ở lần chạy tiếp theo.
- Điện thoại mặc định được đặt bằng `phone-harness config set platform ios|android`;
  `phone-harness config` hiển thị mọi thiết lập và nguồn gốc của chúng;
  `PHONE_HARNESS_PLATFORM=android phone-harness …` ghi đè cho một lần gọi.
- `phone-harness --doctor` kiểm tra điện thoại mặc định; `--doctor ios` hoặc
  `--doctor android` kiểm tra chiếc còn lại.
- Chạy lại việc đăng ký skill sau `phone-harness update` để
  bản sao của agent khớp với code. `phone-harness update` thực hiện việc nâng cấp:
  `uv tool upgrade phone-harness` khi đây là một uv tool, `git pull
  --ff-only` trong một bản checkout, nếu không nó in ra `pip install -U
  phone-harness` và không chạy lệnh đó. Nó không bao giờ tự cập nhật. Một
  bản phát hành PyPI mới hơn được thông báo bằng một dòng stderr, tối đa mỗi ngày một lần, và chỉ trên
  một terminal; `PHONE_HARNESS_NO_UPDATE_CHECK=1` bỏ qua việc kiểm tra.
- **Đã chọn đám mây?** Nếu cần, hãy dùng `phone-harness cloud login`. Với
  sự chấp thuận của người dùng, `phone-harness cloud start` dùng `cloud.phone` nếu đã đặt,
  nếu không thì một chiếc Android tạm thời. Đối với một điện thoại cụ thể từ `phone-harness cloud ls`,
  `phone-harness cloud start PHONE` chấp nhận một id trong danh mục, một nhãn, hoặc
  `ios` / `android` khi nó chỉ đúng một điện thoại. Một chiếc Android cần adb, xem bên dưới.
  Một chiếc iPhone không cần adb và không cần Mac; việc điều khiển nó là **Cloud iPhone** trong
  skill. Một lần khởi động kéo dài 15 phút trừ khi bạn truyền `--for` (`90s`, `15m`,
  hoặc một số phút). Tài khoản mới nhận $5 credit (100 phút Android).
  Một giả lập cloud Android tính phí 5¢ mỗi phút từ credit đó. Một chiếc cloud iPhone là
  điện thoại thật theo gói thuê bao cố định, từ $80 mỗi tháng: nó không tính phí theo phút. Một tài khoản
  chưa có chiếc nào thì đặt trước một chiếc bằng `phone-harness cloud
  reserve`, với khoản đặt cọc hoàn lại $20 cho mỗi điện thoại: nó in ra một báo giá — báo giá
  đó là chính thức — và một liên kết nơi người dùng thanh toán
  ([setup/cloud.md](setup/cloud.md)).
  Đặt trước chỉ dành cho iPhone (có hoặc không có eSIM). Các giả lập Cloud Android
  thuộc gói $20 và không cần đặt trước.
- **iMessage từ một chiếc cloud iPhone.** `phone-harness cloud imessage request
  DEVICE` yêu cầu Phone Harness bật iMessage cho một điện thoại, miễn phí. Sau đó
  `phone-harness cloud imessage setup DEVICE` ghép nối nó, một lần duy nhất, và
  `phone-harness cloud imessage send DEVICE TO TEXT` gửi một iMessage: chỉ
  văn bản, một người nhận, không có SMS. Người nhận thấy tin đến từ số điện thoại của máy
  khi máy có eSIM, và nếu không thì từ địa chỉ email của Apple Account của máy.
  `phone-harness cloud imessage list DEVICE` đọc những gì điện thoại đã gửi và
  nhận (`--follow` in mỗi tin nhắn mới khi nó đến), và
  `phone-harness cloud imessage watch DEVICE` in mỗi tin mới dưới dạng một dòng
  JSON, để bất kỳ chương trình nào cũng đọc được mà không cần lưu trữ máy chủ. `status` và
  `webhook` (cùng `webhook test`) nằm bên cạnh chúng. Trong một script, các
  helper là `send_imessage(to, text)`, `list_imessages()` và
  `wait_for_imessage()`, helper này chờ một mã dùng một lần hoặc một câu trả lời. Chỉ
  trạng thái `delivered` mới được thấy là đã đến nơi, và `sent`, điều mà một lần gửi trả lời
  khi điện thoại bàn giao tin nhắn cho Messages, không phải là thất bại: đừng bao giờ gửi
  lại để cho chắc chắn. `list` hiển thị nó là `delivered` khi điều đó được thấy, và
  `send --wait-for-delivery` chờ điều đó. Các quy tắc nằm ở mục **iMessage on a
  cloud iPhone** trong skill.

`pip install phone-harness` cũng cài đặt CLI. Nâng cấp bản cài đó bằng
`pip install -U phone-harness` (chính là lệnh mà `phone-harness update` in ra cho trường hợp này).
CLI iPhone trên Windows và Linux cùng các trình khởi chạy từ mã nguồn yêu cầu uv.
Các [ứng dụng BetterMirroring dựng sẵn](integrations/BetterMirroring/README.md#install)
đóng gói sẵn Python và chạy mà không cần uv.

## Làm việc từ bản checkout (dành cho người đóng góp)

```bash
git clone https://github.com/phone-harness/phone-harness ~/.phone-harness
cd ~/.phone-harness
pip install -e .
```

`pip install -e .` chỉ kéo pyobjc trên macOS. Đăng ký skill giống
như ở mục Cài đặt nhanh. Một bản checkout dùng `agent-workspace/` của riêng nó. Vì
bản clone đó nằm ở `~/.phone-harness`, một bản cài pip hoặc uv riêng sẽ lưu
helper trong `~/.local/share/phone-harness/agent-workspace` thay vì
ghi vào bản checkout.

## iPhone

Dùng `ios` trên cả ba hệ thống. Sau khi kiểm tra, chỉ chạy
`phone-harness config set platform ios` nếu người dùng đã chọn đó làm mặc định.

**Windows và Linux** — Dùng Windows gốc bên ngoài WSL, hoặc Linux. Hãy hỏi
trước khi tải xuống BetterMirroring, chạy chẩn đoán hoặc bắt đầu một
phiên. Giải thích rằng các chương trình chạy dưới cùng một tài khoản cục bộ có thể
thấy và điều khiển điện thoại trong tối đa mười phút. Nếu bị từ chối, hãy dừng lại.

1. Với sự chấp thuận, kiểm tra `phone-harness iphone --help` để tìm `start`. Nếu
   lệnh bị thiếu, hãy làm theo [CLI cũ hơn](#cli-cũ-hơn) trước khi tiếp tục.
2. Chạy `phone-harness doctor ios`. Lần kiểm tra đầu tiên có thể dùng uv để tải xuống
   các gói phụ thuộc. Nếu điện thoại dự định đã được kết nối, hãy đi thẳng
   tới [kiểm tra](onboarding.vi.md#4-kiểm-tra). Nếu đã ngắt kết nối, chỉ tiếp tục
   nếu các kiểm tra OCR và Bluetooth đều đạt.
3. Đối với một phiên mới, dùng `phone-harness iphone start` trong một terminal riêng.
   Làm theo hướng dẫn [Windows](integrations/BetterMirroring/windows/README.md#connect-for-cli-use)
   hoặc [Linux](integrations/BetterMirroring/linux/README.md#cli-access).
   Dùng cùng một chiếc iPhone đã mở khóa cho video AirPlay và nhập liệu Bluetooth.
   `phone-harness iphone preview` là riêng biệt và không cấp quyền truy cập cho agent.
4. Chờ **Ready**, rồi [kiểm tra](onboarding.vi.md#4-kiểm-tra). Khi hoàn thành,
   hủy bỏ hoặc thất bại, chỉ dừng bộ thu bạn đã khởi động. Dùng Ctrl+C
   hoặc nhờ người dùng dừng Screen Mirroring.

**Mac** — Để agent điều khiển, hãy làm theo [thiết lập iPhone Mirroring của Apple](setup/ios.md#mac)
và kiểm tra `phone-harness doctor ios`. Chỉ đề nghị [trình cài đặt BetterMirroring](integrations/BetterMirroring/README.md#downloads)
như một ứng dụng tùy chọn để điều khiển thủ công. Hãy hỏi trước khi tải xuống.

### CLI cũ hơn

Nếu CLI đã cài thiếu `iphone start`, hãy dùng một trình khởi chạy từ mã nguồn cho
phiên này. Hãy hỏi trước khi tải xuống hoặc khởi động BetterMirroring. Nếu người dùng
từ chối, hãy dừng lại. Với sự chấp thuận, tải xuống và giải nén trình khởi chạy từ mã nguồn
[Windows](integrations/BetterMirroring/downloads/BetterMirroring-Windows.zip?raw=1)
hoặc [Linux](integrations/BetterMirroring/downloads/BetterMirroring-Linux.zip?raw=1).

Với uv trên PATH, chỉ chạy lệnh tương ứng trong thư mục đã giải nén.
Giữ `--prepare` để trình khởi chạy xác minh mã nguồn đã ghim mà không mở
bản xem trước thủ công.

- Windows PowerShell — `.\BetterMirroring-Windows.cmd --prepare`
- Linux — `sh BetterMirroring-Linux.sh --prepare`

Chỉ tiếp tục nếu trình khởi chạy thoát thành công và in ra đường dẫn tới
kho lưu trữ đã được xác minh SHA-256. Khi thất bại, báo lỗi và dừng lại. Không bao giờ
bỏ qua việc xác minh hoặc thay thế bằng tệp ZIP của trình khởi chạy, một đường dẫn đoán mò hoặc một bản
tải xuống khác.

Thay `PATH_TO_ARCHIVE.zip` bằng đường dẫn chính xác đã in ra, được đặt trong dấu ngoặc kép một lần.
Dùng toàn bộ lệnh này thay cho `phone-harness` cho **mọi thao tác
trong phiên iPhone cá nhân này**, trong mọi terminal.

```sh
uv tool run --python 3.12 --from "PATH_TO_ARCHIVE.zip" phone-harness
```

Thêm `doctor ios` cho mỗi lần kiểm tra, `iphone start` cho bộ thu hoặc
`config set platform ios` chỉ cho một mặc định đã được chọn rõ ràng. Chuyển các
script helper qua pipe tới cùng lệnh đó mà không có lệnh con, kể cả cho phần
kiểm chứng và bản demo. Áp dụng việc thay thế này ngay cả với các ví dụ trong các hướng dẫn khác.
Dùng hướng dẫn này trong suốt phiên, ngay cả khi skill của kho lưu trữ đã
cũ hơn. Để nguyên CLI đã cài và skill đã đăng ký.

## Android

Xem [setup/android.md](setup/android.md), rồi chạy `phone-harness doctor android`.
`phone-harness android` hiển thị các điện thoại đã biết; `phone-harness android awake --bg`
giữ một chiếc mở khóa cho một tác vụ dài và `phone-harness android rest` kết thúc việc đó.

## Cả hai

Thiết lập từng chiếc như trên; `phone-harness config set platform …` chọn mặc định,
`PHONE_HARNESS_PLATFORM=…` chọn theo từng lần gọi. Hai điện thoại trên bàn không bao giờ cản trở nhau —
iPhone dùng kết nối cục bộ trên Mac, Windows hoặc Linux, Android dùng adb. Một
cloud iPhone là con đường thứ ba: các thao tác qua HTTPS, được trình bày trong skill.

`phone-harness config set telemetry false` tắt telemetry sử dụng, và
`DO_NOT_TRACK=1` hoặc `PHONE_HARNESS_TELEMETRY=0` trong môi trường cũng vậy. Dưới Hermes, telemetry
tắt trừ khi bạn chọn bật bằng `phone-harness config set telemetry true`. Khi bạn
đăng nhập vào Phone Harness Cloud, telemetry được liên kết với tài khoản của bạn.

## Khi gặp lỗi

Đối với iPhone trên Windows và Linux, hãy làm theo các bước [cấp quyền và chọn CLI](#iphone)
trước. Với CLI đã chọn, chạy `phone-harness doctor ios` hoặc
`phone-harness doctor android` cho điện thoại đã chọn.

- **Windows** — Kiểm tra xem có ngôn ngữ Windows OCR đã cài và hỗ trợ thiết bị ngoại vi Bluetooth
  LE hay không.
- **Linux** — Kiểm tra OCR tiếng Anh cục bộ, BlueZ trên D-Bus hệ thống, GATT,
  quảng bá LE và quyền ghép nối. Xem
  [yêu cầu của Linux](integrations/BetterMirroring/linux/README.md#requirements).
- **Bộ thu không xuất hiện trong Screen Mirroring** — Xác nhận cả hai thiết bị dùng chung
  Wi-Fi đáng tin cậy với khả năng khám phá cục bộ và bộ thu vẫn đang chạy.
- **Không có Ready hoặc mất kết nối** — Dừng nhập liệu. Kiểm tra video trực tiếp và
  bàn phím Bluetooth cùng thao tác chạm trên cùng một chiếc iPhone đã mở khóa, dựng đứng với
  Zoom ở mức 1×. Chờ người dùng kết nối lại và kiểm tra lại.
- **iPhone trên Mac — ảnh chụp trống/đen**: Screen Recording đã được cấp nhưng
  ứng dụng chạy lệnh của bạn chưa được khởi động lại; hoặc Mirroring đang hiển thị một màn hình trung gian (iPhone in Use /
  Connect / Mac Locked) — hãy xử lý nó trên Mac, khóa iPhone nếu nó báo đang được sử dụng.
- **iPhone trên Mac — chạm không có tác dụng**: thiếu Accessibility, hoặc một cửa sổ khác đã cướp
  tiêu điểm (các helper sẽ kích hoạt lại cửa sổ; kiểm tra xem có hộp thoại macOS nào không).
- **iPhone trên Mac — `--doctor` báo thiếu pyobjc trên một bản cài đang hoạt động**: nó đang
  chạy một Python khác với Python có pyobjc. Chạy lại lệnh ở mục
  Cài đặt nhanh, hoặc dùng đúng trình thông dịch mà `pip install -e .` đã dùng trong một bản checkout.
  Hoặc `pip install pyobjc-framework-Quartz pyobjc-framework-Vision
  pyobjc-framework-Cocoa` cho trình thông dịch đó.
- **Android — `unauthorized`**: mở khóa điện thoại và chạm Allow trên hộp thoại "Allow
  USB debugging?" (rút ra cắm lại nếu hộp thoại không xuất hiện).
- **Android — `no-device`**: USB debugging đang tắt, vấn đề ở cáp/cổng, hoặc với Wi‑Fi:
  Wireless debugging đã tự tắt (nó tự tắt sau khi khởi động lại) hoặc điện thoại ở mạng khác
  với Mac. `adb devices` cho thấy adb nhìn thấy gì.
- **Android — `locked`**: mở khóa điện thoại; `phone-harness android awake` giữ
  nó thức trong suốt phiên. Harness không bao giờ nhập PIN.
- **Cloud iPhone — `the cloud iPhone is locked or asleep`**: nó bị bỏ không
  và đã ngủ. `wake()` đánh thức nó và bước đó có thể chạy lại. Một chiếc cloud
  iPhone được thiết lập không có mật mã, nên không có gì để nhập và không
  có gì phải hỏi người dùng.
- **Cloud iPhone — một iMessage bị từ chối**: tin nhắn cho biết lý do và việc cần
  làm. `imessage_not_enabled` nghĩa là hãy yêu cầu bằng `phone-harness cloud
  imessage request DEVICE`, và Phone Harness sẽ bật nó;
  `imessage_needs_setup` nghĩa là chạy `phone-harness cloud imessage setup DEVICE`;
  `phone-harness cloud imessage status DEVICE` hiển thị một lần tạm dừng, các giới hạn và
  mức sử dụng. Một lần thiết lập báo rằng các phím tắt của điện thoại bị thiếu là việc của Phone
  Harness phải sửa: không ai tự dựng chúng.
- **Android — cây giao diện không khả dụng trên một số màn hình**: màn hình đó không bao giờ
  đứng yên (có thứ gì đó đang chuyển động), nên `uiautomator` từ chối; hãy đọc `screenshot()`
  thay thế hoặc chuyển sang một màn hình ổn định.
