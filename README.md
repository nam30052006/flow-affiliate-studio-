# FlowAffiliate Studio — Công cụ tạo Video TikTok Affiliate 1-Click với Google Flow

Công cụ giao diện web HTML kết hợp cầu nối local `server.py` (Python chuẩn, không cần cài thư viện ngoài) để tạo video TikTok Affiliate từ **Ảnh khuôn mặt + Ảnh mẫu áo + Prompt** thông qua các model lõi của Google Flow (`Omni Flash 1.2`, `Veo 3.1 Fast / Flagship / Lite`, và `Nano Banana 2.1`).

## Tệp trong dự án
- `index.html`: Giao diện Studio hoàn chỉnh, chứa sẵn 14 mẫu TikTok Affiliate 1-Click, hỗ trợ cả chạy qua cầu nối local (`server.py`) lẫn chạy trực tiếp trên điện thoại / GitHub Pages (Mobile Direct Mode).
- `server.py`: Cầu nối local tại `http://127.0.0.1:8765` xử lý upload ảnh, Google OAuth 2.0, ghép AI Mặc Thử (`Nano Banana 2.1`), tạo video bất đồng bộ (`Omni Flash 1.2` / `Veo 3.1`), lưu video MP4 vào `outputs/`.
- `start.bat`: Khởi chạy nhanh 1-click trên Windows và tự mở trình duyệt.

## Cách sử dụng trên máy tính (Có cầu nối Python)
1. Chạy `start.bat` (hoặc chạy `python server.py` rồi mở `http://127.0.0.1:8765`).
2. Nhấn **Kết nối Google Flow** ở góc trên bên phải để chọn một trong các cách:
   - **Đăng nhập Google (OAuth 2.0)**: Nạp `client_secret_*.json` từ Google Cloud Credentials.
   - **Google AI Studio Key**: Dán `GEMINI_API_KEY` từ `https://aistudio.google.com/apikey` và bấm **Lưu & Kiểm tra kết nối thực tế**.
   - **Google Flow Web (`labs.google/fx/tools/flow`)**: Nếu dùng credit gói Google AI Pro/Ultra trên web, bấm **Mở Google Flow Web + Copy Prompt** để tự động copy prompt chuẩn Ingredients và thả 2 ảnh đã tải lên.
3. Tải lên **Ảnh khuôn mặt** và **Ảnh mẫu áo**, chọn mẫu TikTok 1-Click (hoặc sửa prompt/thời lượng/tỷ lệ `9:16`/chất lượng `1080p`), sau đó nhấn **⚡ TẠO VIDEO AI 1-CLICK** (`Ctrl+Enter`).
4. Video hoàn chỉnh được phát trực tiếp trên trình duyệt và tự động lưu vào `c:\4\outputs\`.

## Chạy trên điện thoại 24/7 bằng GitHub Pages (Miễn phí, không cần máy tính)
1. Tạo một repository mới trên GitHub (ví dụ `flow-affiliate-studio`).
2. Đẩy toàn bộ mã nguồn trong `c:\4` lên GitHub (`.gitignore` đã tự động loại bỏ `.flow_config.json` và `outputs/` để **không bao giờ lộ API Key hay Client Secret lên GitHub**).
3. Trong repo GitHub, vào **Settings → Pages → Build and deployment → Source**: chọn **Deploy from a branch**, chọn nhánh **`main`** và thư mục **`/ (root)`**, rồi bấm **Save**.
4. Chờ ~30–60 giây để GitHub cấp link `https://<ten-github>.github.io/<ten-repo>/`. Mở link này trên **Safari (iPhone)** hoặc **Chrome (Android)**:
   - Bấm **Chia sẻ → Thêm vào Màn hình chính** (iPhone) hoặc **Menu ⋮ → Thêm vào màn hình chính** (Android) để mở toàn màn hình như app.
   - Bấm **Cài đặt Kết nối → Tab 2 (Gemini API Key)** để dán API Key (chỉ lưu trong `localStorage` của riêng điện thoại bạn).
   - Chọn ảnh từ thư viện / camera, bấm **✨ AI Đọc Mẫu Áo**, rồi bấm **Mở Google Flow Web + Copy Prompt** hoặc **⚡ TẠO VIDEO AI 1-CLICK** (khi Key có Billing) và tải MP4 thẳng về máy.
