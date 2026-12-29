* [ ] 

# VideoBox — Tải video TikTok thành ZIP

Ứng dụng Python chạy giao diện trong trình duyệt trên máy tính của bạn. Nhập liên kết trang cá nhân TikTok, đợi xử lý và tải file ZIP chứa các video đã tải thành công.

## Chạy ứng dụng trên máy này

Nhấp đúp **`run.command`**. Trình duyệt sẽ tự mở trang ứng dụng. Giữ cửa sổ Terminal đang chạy mở trong lúc sử dụng; đóng ứng dụng bằng `Ctrl+C` trong Terminal.

Hoặc mở Terminal trong thư mục dự án và chạy:

```bash
.venv/bin/python app.py
```

Nếu trình duyệt không tự mở, sao chép địa chỉ `http://127.0.0.1:...` được in trong Terminal vào trình duyệt. Mỗi lần chạy ứng dụng có thể dùng một cổng khác.

## Sử dụng

1. Sao chép liên kết trang cá nhân dạng `https://www.tiktok.com/@username` và dán vào trang web. Ứng dụng không nhận liên kết rút gọn hay liên kết video riêng lẻ.
2. Chọn số video tải cùng lúc (mặc định 3), rồi chọn **Tải video & tạo ZIP** và theo dõi trạng thái. Nếu TikTok giới hạn truy cập hoặc thường báo lỗi, thử giảm xuống 1 hoặc 2. Có thể mở **Xem nhật ký hoạt động** để xem chi tiết.
3. Khi hoàn tất, chọn **Tải file ZIP về máy**. Trình duyệt sẽ lưu file vào thư mục tải xuống theo cài đặt của bạn.
4. Nếu cần, chọn **Dừng tải** để hủy và dọn dữ liệu tạm. Chỉ chạy một tác vụ mỗi lần.

Ứng dụng chọn định dạng có hình ảnh và bỏ qua tệp chỉ có âm thanh như MP3. Một số video có thể không có tiếng nếu TikTok chỉ cung cấp luồng hình. Ứng dụng ưu tiên định dạng có độ phân giải và tốc độ khung hình cao, sau đó đến bitrate, trong các bản TikTok cung cấp. Video chất lượng cao có thể tốn thời gian và dung lượng hơn; không thể bảo đảm 1080p hoặc cải thiện chi tiết của bản nguồn. FFmpeg giúp ghép hình và tiếng khi chúng được cung cấp riêng.

ZIP được lưu tạm trong thời gian ứng dụng chạy; hãy tải ZIP về máy trước khi đóng ứng dụng. Cần đủ dung lượng trống cho video tạm và file ZIP.

* [ ] Cài đặt trên máy khác

Yêu cầu Python 3.10 trở lên và kết nối Internet. Nếu cần ghép các định dạng video/âm thanh, cài [FFmpeg](https://ffmpeg.org/download.html) và đưa vào PATH.

macOS/Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

Windows (chạy trong PowerShell):

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe app.py
```

Không sao chép thư mục `.venv` giữa các máy; hãy tạo lại. Không cần khóa API hay cấu hình `.env`. Khi TikTok thay đổi, có thể cập nhật `yt-dlp` bằng lệnh tương ứng:

```bash
.venv/bin/python -m pip install -U -r requirements.txt
```

Trên Windows thay `.venv/bin/python` bằng `.venv\Scripts\python.exe`.

Chỉ tải nội dung bạn có quyền tải và sử dụng. Tài khoản riêng tư, yêu cầu đăng nhập, giới hạn vùng hoặc thay đổi của TikTok có thể khiến một số hoặc toàn bộ video không tải được. Ứng dụng không vượt qua những giới hạn đó và không bảo đảm lấy đủ mọi video. Nếu phát hiện lỗi khi tải, trang sẽ cảnh báo và ZIP chỉ chứa các video hoàn tất.

## Kiểm tra

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Triển khai trên Vercel

Ứng dụng hiện dùng tiến trình nền, bộ nhớ và tệp tạm của một tiến trình để giữ trạng thái và ZIP. Vercel Functions có thể ngừng tiến trình hoặc xử lý yêu cầu bằng một instance khác, do đó không bảo đảm tác vụ hoàn tất hoặc ZIP còn truy cập được. Các tối ưu tải song song không giải quyết giới hạn này.

Để chạy tin cậy trên Internet, cần chuyển tác vụ tải và đóng ZIP sang một worker hoạt động bền vững, lưu trạng thái trong kho dữ liệu dùng chung và lưu ZIP trong object storage. Cần bổ sung xác thực và phân quyền theo người dùng: `APP_TOKEN` được nhúng vào trang chỉ phục vụ bảo vệ yêu cầu, không phải mật khẩu đăng nhập. Nếu mở công khai mã hiện tại, khách truy cập có thể xem trạng thái hoặc ZIP của tác vụ chung.

Trong lúc chưa có worker và kho lưu trữ phù hợp, hãy chạy ứng dụng local theo hướng dẫn trên.
