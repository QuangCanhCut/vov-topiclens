# VOV Data Collector (`vov_data_collector`)

**Trạng thái:** Hoàn tất thu thập đợt 1 (2.611 bản ghi cục bộ: 2.605 `original` DOCX, 2.569 `edited` DOCX, 2.151 `audio`) — Giai đoạn 01 của [VOV-TopicLens](../README.md)

## 1. Tổng quan Module

`vov_data_collector` là công cụ Python chạy tuần tự qua Playwright (chỉ đọc — read-only) dùng để tải các tệp âm thanh phát thanh và văn bản transcript tiếng Việt (`original` ASR DOCX, `edited` DOCX và tệp âm thanh) từ giao diện được cơ quan cho phép trên máy cục bộ.

Theo thiết kế trong [`collector.py`](collector.py):

- Chỉ tương tác qua giao diện trình duyệt đã đăng nhập, không gọi API nội bộ trái phép.
- Không đọc, thu thập hay lưu cookie, session token, mật khẩu hoặc header xác thực.
- Không sửa đổi, gán nhãn lại hay ghi đè dữ liệu trên hệ thống nguồn.
- Chạy tuần tự trên một phiên trình duyệt duy nhất với thời gian nghỉ bắt buộc giữa mỗi tệp (`--delay >= 1.0`).

## 2. Vị trí trong Kiến trúc VOV-TopicLens

Module này đảm nhiệm **Giai đoạn 01: Thu thập Dữ liệu**:

```text
Giao diện VOV được cấp phép ─▶ vov_data_collector (Giai đoạn 01) ─▶ vov_data_collector/data/ (Dữ liệu thô)
                                                                          │
                                                                          ▼ (Đầu vào chỉ đọc)
                                                              vov_data_preprocessing (Giai đoạn 02, Kế hoạch)
```

Mọi tệp trong `vov_data_collector/data/` được lưu giữ hoàn toàn cục bộ và bị loại trừ khỏi Git.

## 3. Các Tính năng Đã Triển khai

Đối chiếu trực tiếp từ [`collector.py`](collector.py), công cụ hiện hỗ trợ:

- **Hiệu chỉnh Selector Tương tác (`--setup`)**: Sử dụng trình chọn DOM chặn sự kiện click (`PICK_JS`) để ghi lại CSS selector của dòng bảng, nút xem chi tiết, nút đóng popup và nút chuyển trang kế tiếp (tùy chọn) vào tệp cục bộ `selectors.json`.
- **Khóa Nhận dạng Cục bộ Nhất quán (`local_key`)**: Tạo mã băm SHA-256 dài 24 ký tự từ các cột nhận dạng cấu hình (`identity_cells`, `title_cell`), tự động bỏ qua số thứ tự và dòng danh mục dễ thay đổi.
- **Lọc theo Trạng thái Dòng**: Lọc các dòng theo cột trạng thái (`status_cell`, mặc định cột `4`) khớp `required_status` (mặc định `'HOÀN THÀNH'`).
- **Bốn Chế độ Tải xuống**: Hỗ trợ tải DOCX gốc (`original`), DOCX đã sửa (`edited`), cả hai loại DOCX (`docs`), âm thanh (`audio`), hoặc cả ba định dạng (`all`, ưu tiên thứ tự `original` -> `audio` -> `edited` để bảo đảm các tệp chính luôn tải trước bản `edited` tùy chọn).
- **Ghi Tệp Nguyên tử & Kiểm tra Hợp lệ**:
  - Tải vào tệp tạm `<local_key>.part`, kiểm tra hợp lệ rồi mới đổi tên sang tệp đích.
  - **Kiểm tra DOCX**: Xác minh tệp ZIP khác rỗng, chứa `word/document.xml` và vượt qua kiểm tra toàn vẹn `ZipFile.testzip()`.
  - **Kiểm tra Âm thanh**: Từ chối trang lỗi HTML/XML/JSON trả về nhầm và nhận diện định dạng qua magic bytes (`.mp3`, `.m4a`, `.wav`, `.ogg`, `.flac`, `.webm`, `.wma`, `.amr`, `.aiff`).
- **Lưu Trạng thái SQLite & Tiếp tục (Resume)**: Ghi metadata bản ghi và trạng thái từng tệp (`ok`, `unavailable`, `error`), kích thước byte và mã băm SHA-256 vào `state.sqlite3`.
- **Xuất Manifest JSONL**: Xuất nguyên tử `manifest.jsonl` sau mỗi 25 bản ghi được xử lý và khi kết thúc hoặc dừng chương trình.
- **Cơ chế Bảo vệ An toàn**: Tự dừng khi phát hiện toàn bộ dòng trên trang ra cùng một fingerprint, lặp lại toàn bộ trang khi phân trang, hết phiên đăng nhập (`login` trong URL), overlay tải bị treo hoặc gặp `3` lỗi liên tiếp (`max_consecutive_errors = 3`). Với các lỗi UI thường gặp: tự thử click lại 1 lần với `force=True` sau khi menu dropdown ổn định (`200ms`), đánh dấu `unavailable` (không cộng lỗi liên tiếp) nếu bản `edited` tùy chọn không phát sinh tải xuống sau khi click, tự kiểm tra trạng thái trang và thử bấm Next lại 1 lần nếu bảng chưa kịp chuyển trang, và ghi cảnh báo `[warn-duplicate-on-page]` / bỏ qua `[skip-duplicate-on-page]` cho bản ghi trùng khóa trên cùng một trang.

## 4. Các Thư viện Phụ thuộc Thực tế

- **Python**: `3.10+`
- **Gói bên thứ ba** (khai báo trong [`requirements.txt`](requirements.txt)):
  - `playwright>=1.51,<2` (đã kiểm tra với phiên bản `1.66.0`)
- **Trình duyệt**: Playwright Chromium
- **Chỉ dùng thư viện chuẩn Python** (không cần cài thêm): `argparse`, `hashlib`, `json`, `pathlib`, `sqlite3`, `sys`, `time`, `zipfile`.

## 5. Hướng dẫn Cài đặt trên Windows & Môi trường Ảo

Mở PowerShell tại thư mục `vov_data_collector/`:

```powershell
cd vov_data_collector
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Nếu máy không có lệnh `py`, hãy thay bằng `python`. Không cần kích hoạt (activate) môi trường ảo khi gọi trực tiếp `.\.venv\Scripts\python.exe`.

### Cài đặt Playwright Chromium

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
```

> **Lưu ý:** Nếu một phiên thu thập dữ liệu đang chạy, tuyệt đối **không** chỉnh sửa, tạo lại hay nâng cấp gói bên trong `.venv/`.

## 6. Cấu hình và Thiết lập Selector

Chạy lệnh hiệu chỉnh giao diện một lần (không tải tệp nào ở bước này):

```powershell
.\.venv\Scripts\python.exe collector.py --setup
```

1. Cửa sổ Chromium phóng to sẽ mở ra. Truy cập trang được cấp phép, đăng nhập thủ công và mở **trang đầu tiên** của danh sách bản ghi hợp lệ.
2. Quay lại terminal và nhấn `Enter`.
3. Click biểu tượng con mắt / xem chi tiết ở **dòng dữ liệu đầu tiên** (không click vào tiêu đề bảng).
4. Nhập `Y` (hoặc nhấn `Enter`) nếu danh sách có nút chuyển trang tiếp theo rồi click vào nút đó; ngược lại nhập `n` để dùng chế độ chuyển trang thủ công sau này.
5. Chờ popup chi tiết đầu tiên mở ra, sau đó click đúng nút đóng (`X`) của popup (không click nút đóng cửa sổ trình duyệt).

`collector.py` lưu tệp `selectors.json` (đã được Git loại trừ) gồm:

- `row_selector`, `open_selector`, `close_selector`, `next_selector`
- `identity_cells` (mặc định `[1, 2, 3]`) và `title_cell` (mặc định `1`)
- Tùy chọn nâng cao trong file: `status_cell` (mặc định `4`) và `required_status` (mặc định `'HOÀN THÀNH'`)

Cần giữ nguyên bố cục, bộ lọc, thứ tự sắp xếp và giao diện giữa các lần chạy. Nếu giao diện thay đổi, hãy chạy lại `--setup`.

## 7. Tham số Dòng lệnh Hỗ trợ

Toàn bộ các cờ dưới đây được đối chiếu trực tiếp từ hàm `main()` trong [`collector.py`](collector.py):

| Cờ (Flag) | Giá trị / Kiểu | Mặc định | Mô tả |
| --- | --- | --- | --- |
| `--setup` | cờ bật/tắt | `False` | Chế độ hiệu chỉnh selector tương tác; lưu `selectors.json`. |
| `--mode` | `docs`, `original`, `audio`, `all` | `docs` | Loại tệp cần tải (`docs` = `original` + `edited`). |
| `--limit` | số nguyên (`>= 1`) | `3` | Số bản ghi mới/chưa đủ tệp tối đa mỗi lượt chạy (loại trừ lẫn nhau với `--all`). |
| `--all` | cờ bật/tắt | `False` | Duyệt toàn bộ bản ghi truy cập được theo thứ tự tuần tự, bỏ giới hạn số lượng (loại trừ lẫn nhau với `--limit`). |
| `--delay` | số thực (`>= 1.0`) | `1.5` | Thời gian nghỉ (giây) sau mỗi lần tải một tệp. |
| `--output` | đường dẫn | `vov_data_collector/data` | Thư mục lưu tệp tải về, `state.sqlite3` và `manifest.jsonl`. |
| `--manual-pages` | cờ bật/tắt | `False` | Dừng nhắc người vận hành tự chuyển trang thủ công (`Enter` sang trang sau, `q` để thoát). |
| `--skip-errors` | cờ bật/tắt | `False` | Bỏ qua các tệp từng ghi nhận trạng thái `error` hoặc `unavailable` thay vì thử tải lại. |
| `--url` | chuỗi URL | `None` | URL mở sẵn cục bộ khi khởi chạy trình duyệt (tùy chọn). |

> **Phân biệt quan trọng:** `--all` bỏ giới hạn số bản ghi (`--limit`), còn `--mode all` chọn tải cả ba loại tệp (`original`, `edited`, `audio`).

## 8. Ví dụ Sử dụng

### Chạy Thử Nghiệm Nhỏ (Khuyến nghị trước khi tải hàng loạt)

```powershell
# Tải DOCX gốc và đã sửa cho tối đa 3 bản ghi chưa hoàn tất
.\.venv\Scripts\python.exe collector.py --mode docs --limit 3

# Mở rộng chạy thử 20 bản ghi với độ trễ 2 giây
.\.venv\Scripts\python.exe collector.py --mode docs --limit 20 --delay 2
```

### Tải theo Từng Loại Tệp

```powershell
# Chỉ tải DOCX gốc (ASR) trên toàn bộ các trang
.\.venv\Scripts\python.exe collector.py --mode original --all --delay 2

# Tải DOCX gốc + DOCX đã sửa trên toàn bộ các trang
.\.venv\Scripts\python.exe collector.py --mode docs --all --delay 3

# Chỉ tải tệp âm thanh
.\.venv\Scripts\python.exe collector.py --mode audio --all --delay 3

# Tải cả 3 loại tệp (DOCX gốc, DOCX đã sửa, âm thanh)
.\.venv\Scripts\python.exe collector.py --mode all --all --delay 3
```

### Chuyển trang Thủ công, Bỏ qua Lỗi và Chỉ định Thư mục Lưu

```powershell
# Tự bấm chuyển trang khi nút phân trang tự động không ổn định
.\.venv\Scripts\python.exe collector.py --mode docs --all --manual-pages

# Tiếp tục chạy nhưng bỏ qua các tệp từng báo error
.\.venv\Scripts\python.exe collector.py --mode all --all --skip-errors

# Lưu dữ liệu vào phân vùng lưu trữ cục bộ được phê duyệt
.\.venv\Scripts\python.exe collector.py --mode docs --all --output "D:\Authorized_VOV_Storage\data"
```

## 9. Giới hạn Tải và Kiểm soát Tốc độ

- Mặc định khi không truyền `--all`, chương trình giới hạn `--limit 3` để tránh tải hàng loạt ngoài ý muốn.
- `--delay` bắt buộc tối thiểu `1.0` giây (truyền nhỏ hơn `1` sẽ báo lỗi và dừng). Nên tăng lên `2.0`–`3.0` giây khi tải số lượng lớn để giảm tải cho hệ thống nguồn.
- Quá trình tải chạy tuần tự trên một tab trình duyệt duy nhất. Không chạy song song nhiều tiến trình collector vào cùng một thư mục `--output`.

## 10. Chức năng Tiếp tục (Resume)

- Có thể nhấn `Ctrl+C` bất cứ lúc nào để dừng an toàn; các tệp đã tải xong vẫn được giữ nguyên và lưu trạng thái trong `state.sqlite3`.
- Để chạy tiếp, chạy lại đúng lệnh với cùng thư mục `--output` và `selectors.json`, bắt đầu từ trang 1 của danh sách có cùng thứ tự sắp xếp.
- Với mỗi cặp `(local_key, kind)`, `collector.py` chỉ bỏ qua nếu `status == 'ok'`, tệp tồn tại trên đĩa và kích thước byte khớp với giá trị `bytes > 0` đã lưu.
- Các tệp có trạng thái `unavailable` hoặc `error` sẽ tự động được thử lại ở lần chạy sau, trừ khi truyền cờ `--skip-errors` (bỏ qua cả nhóm `error` và `unavailable`).

## 11. Lưu trữ SQLite và Metadata

`state.sqlite3` gồm hai bảng:

- `records(key, title, cells)`: Lưu `local_key`, tiêu đề bản ghi và toàn bộ nội dung các ô hiển thị ở dạng mảng JSON.
- `downloads(key, kind, path, bytes, sha256, status, note)`: Lưu đường dẫn tương đối, dung lượng byte, mã băm SHA-256, trạng thái (`ok`, `unavailable`, `error`) và ghi chú lỗi (nếu có).

`manifest.jsonl` đồng bộ dữ liệu từ `records` và `downloads` (mỗi dòng là một JSON object chứa `local_key`, `title`, `visible_cells` và `files`).

Để thống kê nhanh số lượng tệp theo loại và trạng thái bằng Python (chỉ đọc):

```powershell
.\.venv\Scripts\python.exe -c "import sqlite3; db=sqlite3.connect('data/state.sqlite3'); print(db.execute('SELECT kind, status, COUNT(*) FROM downloads GROUP BY kind, status').fetchall())"
```

## 12. Cấu trúc Thư mục Dữ liệu Đầu ra

```text
data/
├── original/
│   └── <local_key>.docx
├── edited/
│   └── <local_key>.docx
├── audio/
│   └── <local_key>.<ext>        # ví dụ: .mp3, .m4a, .wav
├── state.sqlite3
└── manifest.jsonl
```

## 13. Xử lý Sự cố Thường gặp

- **`Ambiguous ...` hoặc `Cannot find ...`**: Giao diện thay đổi hoặc có nhiều phần tử hiển thị trùng khớp. Kiểm tra lại trang đang mở và chạy lại `--setup`.
- **`Table columns differ from selectors.json`**: Cần cập nhật lại chỉ số cột đếm từ 0 của `identity_cells` và `title_cell` trong `selectors.json`.
- **`Duplicate record fingerprints on page`**: Tập cột `identity_cells` hiện tại không đủ phân biệt các dòng trên cùng một trang. Cần bổ sung thêm chỉ số cột định danh vào `selectors.json`.
- **`Session expired`**: Phiên đăng nhập hết hạn; mở chạy lại, đăng nhập thủ công và tiếp tục từ trang 1 (trạng thái cũ vẫn được bảo toàn trong SQLite).
- **`Modal loading overlay stuck`** hoặc **`Detail popup failed to load`**: Kiểm tra kết nối mạng / tốc độ phản hồi máy chủ, tăng `--delay` rồi chạy tiếp.
- **`Next button not found` / `Next page disabled`**: Có thể đã đến trang cuối hoặc selector nút Next bị đổi. Đối chiếu lại tổng số bản ghi thực tế; dùng `--manual-pages` nếu cần.
- **Dừng với `consecutive=3/3`**: Công cụ tự ngắt sau 3 lỗi liên tiếp để tránh gửi request lặp khi có sự cố. Kiểm tra thông báo lỗi và cột `note` trong `state.sqlite3` trước khi chạy lại.

## 14. Hướng dẫn Bảo mật và Quyền riêng tư

- Chỉ vận hành trên máy tính và ổ lưu trữ được tổ chức cho phép; tránh thư mục tự động đồng bộ lên cloud cá nhân.
- **Tuyệt đối không** commit `selectors.json`, `data/`, `state.sqlite3`, `manifest.jsonl`, `.venv/`, `.env`, URL nội bộ, thông tin đăng nhập hay dữ liệu mẫu thật lên Git.
- Không gửi transcript thô, manifest metadata hay URL nội bộ cho dịch vụ AI bên ngoài khi chưa có phê duyệt chính thức.

## 15. Giới hạn Hiện tại

- `local_key` được băm từ các ô hiển thị trên bảng UI thay vì ID backend; nếu đổi thứ tự cột hoặc sửa nội dung ô nhận dạng, khóa có thể thay đổi nếu `identity_cells` không giữ nhất quán.
- Kiểm tra DOCX mới dừng ở cấp độ cấu trúc ZIP và sự tồn tại của `word/document.xml`, còn kiểm tra âm thanh mới đọc header/magic bytes chứ chưa giải mã toàn bộ luồng audio.
- Yêu cầu đăng nhập thủ công và giữ cố định bộ lọc/cách sắp xếp giữa các phiên chạy tiếp tục.
- Chạy tuần tự trên một phiên đơn nên tốc độ phụ thuộc hoàn toàn vào UI và độ trễ máy chủ.
- Chưa thực hiện trích xuất văn bản, khử trùng lặp, chấm điểm chất lượng ASR hay gán nhãn chủ đề (thuộc trách nhiệm các giai đoạn sau).

---

[Quay lại README gốc của VOV-TopicLens](../README.md)
