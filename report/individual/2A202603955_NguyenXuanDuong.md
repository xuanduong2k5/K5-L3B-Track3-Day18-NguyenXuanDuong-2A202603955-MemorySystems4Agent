# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- Họ và tên: Nguyễn Xuân Dương
- MSSV: 2A202603955
- Repo: https://github.com/xuanduong2k5/K5-L3B-Track3-Day18-NguyenXuanDuong-2A202603955-MemorySystems4Agent
- Commit code và log core đã chạy: [`146b414d2f96098aa9737d1461e9d3e5fee57383`](https://github.com/xuanduong2k5/K5-L3B-Track3-Day18-NguyenXuanDuong-2A202603955-MemorySystems4Agent/commit/146b414d2f96098aa9737d1461e9d3e5fee57383). Phần bonus bổ sung sau commit này; tại thời điểm kiểm tra phần bonus chưa được commit.
- Môi trường: Python 3.11.9, Windows, PowerShell; core chạy offline. Bonus live dùng Ollama cục bộ, không dùng API key.
- Lệnh tái hiện từ repo root: `python lab/tools/check_frozen.py`, `python lab/tools/test_lab.py lab/tests/autograder -q`, `python lab/tools/test_lab.py lab/tests/student -q`, `python lab/tools/test_lab.py -q`, `python lab/src/benchmark.py`.

## Thiết kế CP1–CP3

- `estimate_tokens` dùng chung cho hai agent: số ký tự sau strip chia xấp xỉ 4, làm tròn lên; chuỗi rỗng là 0.
- `UserProfileStore` tạo `profiles/<user_id>/User.md`, xác thực ID và kiểm tra path nằm trong root. Hồ sơ lưu các field dạng Markdown key-value; CRUD, edit một lần, file size và upsert đều có kiểm tra user riêng.
- `extract_profile_updates` chỉ nhận câu khẳng định; tách tên, nơi ở, nghề, style, sở thích, đồ uống, món ăn và thú cưng. Fact phủ định bị bỏ qua; correction lấy mệnh đề khẳng định mới hơn. Câu hỏi, địa điểm họp và câu đùa không được dùng để ghi đè hồ sơ.
- `CompactMemoryManager` tách messages gần nhất khỏi phần cũ khi tổng context vượt ngưỡng. Summary giữ field facts trước đó qua các lần compact; nếu không trích được fact thì giữ các snippet ngắn. Messages và counter được tách theo thread.
- Baseline chỉ giữ hội thoại trong thread. Advanced ghi profile bền vững, rồi tính prompt từ profile + summary + recent messages; khi trả lời, chỉ chọn fact phù hợp với câu hỏi. Cả hai chạy deterministic offline.

## Hai bảng benchmark CP4

Kết quả lấy từ [benchmark.txt](../../lab/results/benchmark.txt); lần chạy đối chứng thứ hai cho cùng số liệu.

### Standard

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 3192 | 16174 | 0.000 | 1.00 | 0 | 0 |
| Advanced | 3278 | 25076 | 1.000 | 5.00 | 372 | 0 |

### Long-context stress

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2674 | 22689 | 0.000 | 1.00 | 0 | 0 |
| Advanced | 2739 | 8474 | 1.000 | 5.00 | 342 | 9 |

Recall chuẩn hóa NFC + `casefold()` rồi so chuỗi kỳ vọng: tất cả khớp = 1, khớp một phần = 0.5, không khớp hoặc expected rỗng = 0. Quality là heuristic `4 × recall_points + 1` nếu response không rỗng (nếu rỗng thì không cộng điểm này), trong khoảng 0–5; đây không phải đánh giá ngữ nghĩa của LLM.

Agent tokens cộng user và assistant đúng một lần cho mọi lượt, gồm lượt recall. Prompt tokens cộng context ở từng lượt: Baseline gồm history + user hiện tại; Advanced gồm profile + summary + recent messages đã chứa user hiện tại. Memory growth là tổng byte profile cuối trừ đầu suite; compactions cộng mọi thread, gồm thread recall. Mỗi suite dùng state tạm mới; Baseline và Advanced nhận cùng dữ liệu và thứ tự; từng câu recall dùng thread mới, còn expected chỉ được đưa vào hàm chấm.

Standard có 10 conversations, 101 lượt và 14 câu recall; Stress có 1 conversation, 16 lượt và 3 câu recall.

## Phân tích và test CP5

- Advanced nhớ qua instance mới nhờ `User.md`; Baseline có recall 0 vì không mang lịch sử sang thread mới.
- Ở Standard, Advanced tốn prompt hơn (25,076 so với 16,174) do phải nạp profile ở từng lượt; lợi ích này chưa bù chi phí trên hội thoại ngắn. Trong Stress, compact làm prompt Advanced còn 8,474 so với 22,689 của Baseline, với 9 lần compact và recall vẫn 1.000.
- Token hội thoại của Advanced nhỉnh hơn vì response recall có nội dung dài hơn. Profile tăng lần lượt 372 và 342 byte. Các kết quả offline là ước lượng, không phải token billing.
- Bốn test cá nhân kiểm tra CRUD/edit hồ sơ, compact giữ summary và recent messages, recall/correction qua thread mới so với Baseline, và prompt load trên hội thoại dài. Có thêm kiểm tra correction/nhiễu trong core autograder.
- Trong lần chạy đầu, câu correction “không còn ở Đà Nẵng, giờ chuyển sang Huế” làm bộ trích xuất loại nhầm cả fact mới; câu hỏi có đuôi “là gì” cũng từng bị nhận nhầm thành giá trị fact. Đã giới hạn kiểm tra phủ định theo mệnh đề, lọc câu hỏi và giữ field facts qua summary cũ. Kiểm lại: core 27/27, student 4/4; toàn bộ 51/51.
- Giới hạn: extractor là heuristic theo mẫu, chưa hiểu mọi cách diễn đạt; summary ưu tiên fact hồ sơ và có thể bỏ mất chi tiết hội thoại tự do. Ước lượng ký tự/4 và recall substring không đại diện chất lượng ngữ nghĩa thực tế.

Log chạy: [pytest-core.txt](../../lab/results/pytest-core.txt), [pytest-student.txt](../../lab/results/pytest-student.txt), [benchmark.txt](../../lab/results/benchmark.txt). Checker báo 39/39 file khóa không đổi.

## Bonus và tự đánh giá

### B1 — Confidence threshold

`extract_profile_candidates` gán confidence heuristic 0.4 cho câu có dấu hiệu không chắc chắn như “có thể”, 0.95 cho câu khẳng định còn lại. `AdvancedAgent` chỉ ghi fact nếu confidence đạt `confidence_threshold` (mặc định 0.7). Test đối chứng: câu “Có thể mình đang sống ở Nha Trang” không thay Huế tại ngưỡng 0.7, nhưng được ghi tại 0.4; câu khẳng định rõ được ghi ở 0.7. Đây là quy tắc theo từ khóa, không phải xác suất đã hiệu chỉnh; có thể bỏ sót hoặc ghi nhầm fact.

### B2 — Memory decay

Decay mặc định tắt. Bật bằng `agent.enable_decay(timedelta(days=30))`: các fact được xác nhận trong chế độ này có timestamp UTC riêng theo user; trước lượt tiếp theo, fact quá 30 ngày không được xác nhận lại sẽ bị xóa khỏi profile. Mỗi lần khẳng định lại gia hạn timestamp; metadata được giữ qua instance mới. Fact cũ không có metadata không bị xóa tự động. Test dùng đồng hồ giả: xác nhận lại sau 20 ngày, còn nhớ ở ngày 40, hết hạn ở ngày 51; kiểm tra tách user và cập nhật khi decay tắt.

Rủi ro: fact vẫn đúng nhưng lâu không được khẳng định lại có thể bị quên. Decay chỉ xóa field profile có metadata, không xóa nội dung khỏi summary/recent messages; vì vậy không phải cơ chế xóa dữ liệu toàn diện.

### B3 — Live mode

Đã nối `AdvancedAgent` với `build_chat_model(config.model)` khi `config.live_mode` bật và `force_offline=False`; lỗi provider được đưa ra thay vì giả báo thành công. Test model giả kiểm tra provider config, profile, prompt, counter, chuyển chế độ và lỗi. Ngoài ra đã chạy model thật `qwen2.5:1.5b` qua Ollama 0.40.19 cục bộ trên CPU, dùng cùng hai fact giả và tạo instance mới trước recall; mỗi chế độ có state tạm độc lập.

| Chế độ | Câu trả lời recall | Recall | Agent tokens ước lượng | Prompt tokens ước lượng | Thời gian |
|---|---|---:|---:|---:|---:|
| Offline | Mình nhớ: Lan Anh; Nha Trang. | 1.0 | 36 | 72 | 0.02 s |
| Live | Tên bạn là Lan Anh và bạn đang sống ở Nha Trang. | 1.0 | 46 | 109 | 45.40 s |

Log thật: [live-demo.txt](../../lab/results/live-demo.txt). Đây chỉ là một ca so khớp chuỗi, không chứng minh chất lượng tổng quát; thời gian live bao gồm cả khởi tạo model. Chạy cục bộ không có phí API, nhưng tốn bộ nhớ, CPU, điện và thời gian. Nếu dùng provider bên ngoài, profile và ngữ cảnh có thể được gửi tới nhà cung cấp và phát sinh phí; không dùng dữ liệu thật hoặc secret trong demo.

Để chạy lại trên máy đã chuẩn bị, mở một PowerShell:

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11435'
$env:OLLAMA_MODELS = "$env:LOCALAPPDATA\Lab18-Ollama\models"
& "$env:LOCALAPPDATA\Lab18-Ollama\runtime\ollama.exe" serve
```

Trong PowerShell khác tại root repo:

```powershell
$env:LLM_PROVIDER = 'ollama'
$env:LLM_MODEL = 'qwen2.5:1.5b'
$env:OLLAMA_BASE_URL = 'http://127.0.0.1:11435'
$env:LAB_FORCE_OFFLINE = '0'
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
& "$env:LOCALAPPDATA\Lab18-Ollama\venv\Scripts\python.exe" lab\src\benchmark.py --live-demo
```

Runtime và Python environment được cài riêng dưới `%LOCALAPPDATA%\Lab18-Ollama`; máy khác cần tự cài Ollama, model và `langchain-ollama`. Dừng server sau khi dùng. Log test bonus: [pytest-bonus.txt](../../lab/results/pytest-bonus.txt). Toàn bộ test sau bổ sung: 59/59; checker 39/39; hai lần benchmark vẫn giống bảng core ở trên. Tự đánh giá bonus dự kiến B1 3/3, B2 3/3, B3 4/4 = **10/10**, chờ TA xác nhận.

Tự chấm ước lượng theo rubric, không phải điểm TA: C1 5/5, C2 10/10, C3 13/15, C4 10/10, C5 14/15, C6 9/10, C7 10/10, C8 10/10, C9 5/5, C10 6/10 — tổng 92/100. Phần extractor và summary còn giới hạn heuristic.

## AI, tài liệu tham khảo và khó khăn

Copilot AI hỗ trợ triển khai, debug, chạy kiểm tra và biên soạn báo cáo; người học cần tự đọc, kiểm chứng và giải thích bài làm trước khi nộp. Các kiểm tra đã chạy checker, core/student/full tests, benchmark hai lần và demo model cục bộ; không dùng API/model bên ngoài. Tài liệu tham khảo: `docs/contracts.md`, `docs/CHECKPOINTS.md`, `docs/student_guide.md`, `docs/RUBRIC.md` và helper `lab/src/vi_text.py`.

Khó khăn chính là phân biệt correction thật với câu hỏi, địa danh đi họp và câu đùa; giải pháp là chỉ cập nhật field từ mẫu khẳng định có ngữ cảnh, rồi kiểm tra cả fact cũ không xuất hiện trong câu trả lời sau correction.
