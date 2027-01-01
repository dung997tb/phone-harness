# Thiết lập lần đầu

Bạn đang thiết lập phone-harness cùng người dùng, một lần duy nhất. Hỏi càng ít càng
tốt: phát hiện những gì đã có sẵn, và chỉ dừng lại ở các bước
cần đến tay người dùng. Nói cho họ biết chính xác phải làm gì trên điện thoại hoặc trong System
Settings, rồi chờ.

## 0. Nhìn trước khi hỏi

Kiểm tra hệ điều hành, shell, khả năng truy cập mạng và `phone-harness --version`.
Chờ người dùng chọn điện thoại trước khi chạy `phone-harness doctor`.
Trên Windows và Linux, ngay cả việc chẩn đoán iPhone cũng có thể tải xuống các gói phụ thuộc.
Hãy xin phép trước.

## 1. Chọn một chiếc điện thoại

Nếu người dùng chưa chọn, hãy hỏi họ muốn chiếc điện thoại nào.

> Điện thoại nào nên là mặc định của bạn — iPhone của bạn, một chiếc Android trên bàn,
> hay một điện thoại trên đám mây (Android hoặc iPhone)?

Đề nghị **iPhone của chính họ trên macOS, Windows hoặc Linux** ngay cả khi không có điện thoại nào
được cắm vào. Nếu họ muốn cả hai điện thoại cục bộ, hãy hỏi chiếc nào cần thiết lập trước và
chiếc nào nên là mặc định.

Đối với iPhone cá nhân, hãy làm theo bước 2. Đối với Android, chuyển sang bước 3. Đối với
điện thoại đám mây, chuyển sang bước 6. Nếu không thể cài đặt, hãy giải thích
hạn chế đó và đề nghị [API](setup/api.md) cho điện thoại đám mây.

## 2. iPhone cá nhân

Làm theo mục dành cho máy tính đang chạy agent. Giữ các phiên đám mây đang gắn
tách biệt. Chỉ dùng `PHONE_HARNESS_PLATFORM=ios` cho các lệnh iPhone cá nhân
trong phiên này, bao gồm cả phần kiểm tra và bản demo.

### Windows và Linux

Đề nghị BetterMirroring trước khi chạy chẩn đoán iPhone hoặc khởi động
bộ thu. Nếu người dùng đã chấp thuận phiên này, hãy dùng lại sự chấp thuận đó.

> Tôi có thể tải xuống và khởi động BetterMirroring để điều khiển iPhone của bạn
> qua AirPlay và Bluetooth không? Trong phiên mười phút, các chương trình khác
> chạy dưới tài khoản người dùng máy tính của bạn cũng có thể thấy và điều khiển điện thoại.

**Chờ một tiếng đồng ý.** Nếu họ từ chối, bỏ qua việc tải xuống và dừng việc thiết lập này.
Đừng chuyển thiết bị hoặc thuê một chiếc điện thoại. Trên Windows, dùng một terminal Windows
bên ngoài WSL. Trên Linux, dùng trực tiếp bộ thu Linux.

1. Kiểm tra `phone-harness iphone --help` để tìm `start`. Nếu được hỗ trợ, dùng
   CLI đã cài. Nếu lệnh bị thiếu, hãy làm theo [CLI cũ hơn](install.vi.md#cli-cũ-hơn).
   Sau `--prepare`, dùng lệnh với kho lưu trữ đã xác minh chính xác đó
   thay cho `phone-harness` cho mọi thao tác trong phiên iPhone này,
   trong mọi terminal. Dừng lại nếu việc chuẩn bị hoặc xác minh thất bại. Tiếp tục
   làm theo hướng dẫn này ngay cả khi skill đóng gói kèm kho lưu trữ đã cũ hơn.
2. Chạy `phone-harness doctor ios`. Nếu điện thoại đã chọn đã được kết nối,
   bỏ qua tới **Kiểm tra**. Nếu không chắc chắn về mục tiêu, dừng lại và hỏi. Một lần kiểm tra
   kết nối thất bại là điều dự kiến trước khi ghép nối. Chỉ tiếp tục nếu các
   kiểm tra Bluetooth và OCR đều đạt.
3. `phone-harness iphone preview` dành cho việc sử dụng thủ công. Ngay cả **Enable Control**
   ở đó cũng không cấp quyền truy cập cho agent. Nhờ người dùng đóng bản xem trước của họ nếu đang mở.
   Chạy `phone-harness iphone start` trong một terminal riêng và giữ nó chạy.
4. Cho người dùng biết tên Bluetooth và Screen Mirroring đã in ra. Trên cùng
   mạng Wi-Fi đáng tin cậy, nhờ họ mở khóa **một chiếc iPhone**, ghép nối nó trong
   **Settings → Bluetooth** và chọn bộ thu trong **Control Center →
   Screen Mirroring** trên cùng chiếc điện thoại đó. Nhờ người dùng xác nhận các mã
   khớp nhau và chỉ nhập mã AirPlay trên điện thoại nếu được nhắc.
   Để chạm được, giữ điện thoại dựng đứng với **Settings → Accessibility →
   Zoom** bật ở mức **1×**.
5. Chờ **Ready** (video trực tiếp, bàn phím và thao tác chạm), rồi chuyển sang **Kiểm tra**.

Sau bản demo, khi bị từ chối hoặc nếu việc thiết lập bị gián đoạn, chỉ dừng
bộ thu bạn đã khởi động. Dùng Ctrl+C hoặc nhờ người dùng dừng Screen Mirroring.
Để yên các phiên đã có từ trước.

Nếu một lần kiểm tra thất bại, hãy hỗ trợ với yêu cầu cụ thể trong
[hướng dẫn Windows](integrations/BetterMirroring/windows/README.md#connect-for-cli-use)
hoặc [hướng dẫn Linux](integrations/BetterMirroring/linux/README.md#cli-access).

### Mac

Việc agent điều khiển dùng iPhone Mirroring của Apple. Nếu BetterMirroring đã
có trong Applications, hãy để yên nó. Nếu không, đề nghị nó một lần như một phần bổ sung tùy chọn.

> Bạn có muốn tôi tải xuống và cài đặt BetterMirroring không? Nó cho phép
> bạn tự phản chiếu và điều khiển một chiếc iPhone đã mở khóa. Tôi vẫn sẽ dùng
> iPhone Mirroring của Apple cho các tác vụ của agent.

Chỉ sau khi họ đồng ý, tải xuống [trình cài đặt Mac từ mã nguồn](integrations/BetterMirroring/downloads/BetterMirroring-macOS.zip?raw=1),
giải nén nó và chạy `sh BetterMirroring-macOS.command` trong thư mục đã giải nén.
Nó build cục bộ bằng uv. Đừng mở một phiên phản chiếu thứ hai. Nếu họ
từ chối hoặc việc cài đặt thất bại, tiếp tục với thiết lập của Apple.

- Ghép nối iPhone Mirroring với điện thoại một lần (mở ứng dụng; các hộp thoại ghép nối
  cần chiếc điện thoại thật).
- Cấp **Accessibility** và **Screen Recording** trong System Settings →
  Privacy & Security cho ứng dụng chạy lệnh của bạn (một terminal, hoặc ứng dụng
  agent của chính bạn). `phone-harness doctor ios` sẽ nêu tên ứng dụng đó. Screen Recording
  có hiệu lực sau khi ứng dụng đó khởi động lại.

Kiểm tra trước — `phone-harness doctor ios` — và chỉ hỏi những gì còn thiếu.
Giữ chiếc iPhone thật **đã khóa**. Đưa cửa sổ Mirroring lên trước
để kiểm tra. Nếu nó hiển thị một hộp thoại, chờ người dùng xử lý nó.

## 3. Android

- Dùng `phone-harness doctor android` để kiểm tra adb. Làm theo
  [hướng dẫn Android](setup/android.md) hoặc gợi ý cài đặt cho hệ điều hành này.
- Hỏi xem họ có sẵn cáp USB không.
  - **USB:** Developer options (Settings → About phone → chạm Build number 7 lần)
    → USB debugging → cắm cáp → chạm Allow ("Always allow from this computer").
  - **Wi‑Fi:** Developer options → Wireless debugging (bật; cùng Wi‑Fi với
    máy tính) → chạm vào dòng đó → "Pair device with pairing code" → họ đọc cho bạn
    6 chữ số → `phone-harness android pair CODE`.
- `phone-harness config set platform android` nếu nó là mặc định.

Kiểm tra bằng `phone-harness android` và `phone-harness --doctor android`.

## 4. Kiểm tra

Xác nhận điện thoại cục bộ đã chọn trước. Nếu một chiếc cloud Android khiến mục tiêu adb
không chắc chắn, dừng lại và hỏi. Dùng `PHONE_HARNESS_PLATFORM=ios` hoặc
`PHONE_HARNESS_PLATFORM=android` chỉ cho tiến trình đó. Chạy lệnh tương ứng
`phone-harness doctor ios` hoặc `phone-harness doctor android`. Đối với một chiếc iPhone
dùng kho lưu trữ đã xác minh, tiếp tục dùng nó cho đến hết bản demo.

Kiểm tra rằng `connection_state()` trả về `ready`. Nếu không, dừng lại và
báo trạng thái. Trên Mac, chiếc iPhone thật vẫn khóa. Nhờ người dùng
xử lý mọi hộp thoại trong cửa sổ Mirroring. Đối với iPhone trên Windows hoặc Linux
hoặc một chiếc Android trên bàn, giữ điện thoại mở khóa và kiểm tra `ensure_device()`.

Để có một bằng chứng chỉ đọc, kiểm tra `screenshot()` và đọc `screen()`. Mô tả
những gì bạn thấy cho người dùng. Nếu hình ảnh trống hoặc thiếu văn bản, nhờ
họ hiển thị một màn hình đọc được và chờ. Đừng gửi thao tác chạm, vuốt hay gõ phím nào.

Nếu người dùng đã chọn chiếc iPhone này làm mặc định của họ, chạy
`phone-harness config set platform ios` với cùng CLI đó sau phần kiểm chứng.

## 5. Demo (tùy chọn)

Hỏi xem có mở phone-harness.com trên điện thoại (Safari trên iPhone, Chrome
trên Android), chạm "Star on GitHub" và gắn sao cho repo giúp họ không. Chờ một
tiếng đồng ý rõ ràng trước khi mở trình duyệt. Nếu họ từ chối, kết thúc tại đây.

Kiểm tra trang và kho lưu trữ trước khi hành động. Để nguyên một ngôi sao đã có.
Để người dùng xử lý mọi việc đăng nhập. Kiểm tra kết quả trên màn hình.
Nếu phiên tạm dừng, ngắt kết nối, chuyển điện thoại hoặc hiển thị màn hình khóa,
dừng lại và báo trạng thái. Lặp lại việc kiểm tra trước khi tiếp tục.

## 6. Sau đó, một chiếc Android đám mây (chỉ mời một lần, sau phần demo)

Phone Harness Cloud cho người dùng thuê chiếc Android của riêng họ trên đám mây: cùng
một bộ helper, không cần ghép nối gì, và điện thoại giữ nguyên ứng dụng cùng thông tin đăng nhập giữa
các phiên. **Tài khoản mới bắt đầu với $5 credit — 100 phút đầu tiên
miễn phí.** Nếu người dùng đã chọn điện thoại đám mây ngay từ đầu, hãy làm theo
[hướng dẫn thiết lập đám mây](setup/cloud.md) cho chiếc điện thoại đó. Nếu không, chỉ mời một chiếc
Android đám mây một lần duy nhất, sau bản demo trên điện thoại của chính họ.

"Bạn có muốn thêm một chiếc Android đám mây không? Cùng bộ công cụ, không cần cắm gì cả, và
100 phút đầu tiên của bạn miễn phí. Chỉ cần đăng nhập một lần trong trình duyệt."

Với người dùng iPhone, điểm hấp dẫn là kiểm thử trên Android mà không cần sở hữu một chiếc; với
người dùng Android, đó là một chiếc điện thoại thứ hai luôn sẵn sàng. Nếu họ từ chối, ghi
lại trong bản tóm tắt và tiếp tục. Nếu họ đồng ý:

- Nếu cần đăng nhập, `phone-harness cloud login` in ra một URL và một mã.
  Trình duyệt của họ mở ra. Họ tự đăng nhập hoặc tạo tài khoản.
  (Nếu việc đăng ký lúc đó đang theo danh sách chờ, họ tham gia danh sách ở đó;
  lần đăng nhập đó sẽ hết thời gian chờ và họ quay lại khi được mời.) Không bao giờ nhấp
  Sign up, Join hay Approve thay cho họ.
- Xác nhận điện thoại dự định và chi phí trước khi khởi động. Kiểm tra
  `phone-harness config get cloud.phone`. Nếu thiết lập trống,
  `phone-harness cloud start` khởi động một chiếc Android tạm thời mà không cần chọn
  trong danh mục. Nếu không, nó dùng điện thoại đã cấu hình. Đối với một mục tiêu
  khác, dùng `phone-harness cloud start PHONE` với id hoặc
  nhãn đã chọn từ `phone-harness cloud ls`. Nếu không chắc chắn, dừng lại và hỏi.
- Trên điện thoại đám mây đã chọn, lặp lại bằng chứng chỉ đọc mà không có ghi đè
  nền tảng cục bộ và hỏi riêng về bản demo ở bước 5. Giữ trong
  vài phút. Một chiếc cloud Android tính phí theo phút từ credit của họ.
  Một chiếc cloud iPhone là thuê bao cố định và không tính phí theo phút.
  Chỉ dùng `phone-harness cloud stop SID` cho phiên bạn đã khởi động cho
  bản demo này. Để yên các phiên đã có từ trước.
- Người dùng muốn một chiếc cloud iPhone mà tài khoản chưa có chiếc nào (`phone-harness
  cloud ls` không liệt kê điện thoại iOS nào) thì đặt trước một chiếc: hỏi xem nó có nên
  có eSIM không, gói nào, bao nhiêu chiếc, và dùng để làm gì, rồi `phone-harness cloud
  reserve ...`. Đặt trước cần khoản đặt cọc hoàn lại $20 cho mỗi điện thoại. Lệnh
  in ra một báo giá — báo giá đó là chính thức — và một liên kết Stripe Checkout.
  Đưa liên kết cho họ và dừng lại: việc thanh toán là của họ, giống như việc đăng ký.
  Đặt trước chỉ dành cho iPhone (có hoặc không có eSIM). Các giả lập Cloud Android
  thuộc gói $20 và không cần đặt trước.

## Quy tắc

Không bao giờ nhập PIN. Không bao giờ thay đổi một thiết lập nào của điện thoại mà không hỏi. Không bao giờ đăng ký
bất cứ thứ gì cho người dùng hay tiêu credit đám mây của họ vượt quá phần kiểm chứng. Kết nối
điện thoại là việc của người dùng — chuyển lại thông báo của doctor và chờ; đừng
lặp lại việc thử lại. Sau bước này, việc sử dụng hằng ngày là skill phone-harness.
Để biết về thiết lập và khắc phục sự cố, xem [install.vi.md](install.vi.md).
