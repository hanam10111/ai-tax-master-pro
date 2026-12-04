import sqlite3
import hashlib
import time
import re
from datetime import datetime
import requests
from bs4 import BeautifulSoup
import schedule

DB_FILE = "ai_tax_master_knowledge.db"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
}

TAX_KEYWORDS = [
    "thuế", "hóa đơn", "kế toán", "gtgt", "tndn", "tncn", 
    "nhà thầu", "hải quan", "xuất nhập khẩu", "quản lý thuế", 
    "quyết toán", "hoàn thuế", "miễn thuế", "giảm thuế", "phí", "lệ phí"
]

def classify_tax_topic(title: str) -> str:
    t = title.lower()
    if "gtgt" in t or "giá trị gia tăng" in t:
        return "Thuế giá trị gia tăng (GTGT)"
    if "tndn" in t or "thu nhập doanh nghiệp" in t:
        return "Thuế thu nhập doanh nghiệp (TNDN)"
    if "tncn" in t or "thu nhập cá nhân" in t:
        return "Thuế thu nhập cá nhân (TNCN)"
    if "hóa đơn" in t or "chứng từ" in t:
        return "Hóa đơn điện tử"
    if "kế toán" in t or "báo cáo tài chính" in t:
        return "Kế toán doanh nghiệp"
    if "hải quan" in t or "xuất khẩu" in t or "nhập khẩu" in t:
        return "Thuế xuất nhập khẩu & Hải quan"
    if "quản lý thuế" in t or "xử phạt" in t:
        return "Luật Quản lý thuế"
    return "Văn bản hướng dẫn khác"

def fetch_chinhphu_docs():
    """Quét văn bản mới từ Cổng thông tin điện tử Chính phủ"""
    url = "https://vanban.chinhphu.vn/he-thong-van-ban?classid=1&mode=1"
    found = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            rows = soup.find_all("tr")
            for row in rows:
                cols = row.find_all("td")
                if len(cols) >= 3:
                    doc_num = cols[0].get_text(strip=True)
                    issued_date = cols[1].get_text(strip=True)
                    title_tag = cols[2].find("a")
                    title = cols[2].get_text(strip=True)
                    link = "https://vanban.chinhphu.vn" + title_tag["href"] if title_tag and title_tag.has_attr("href") else url
                    
                    if any(kw in title.lower() for kw in TAX_KEYWORDS):
                        found.append({
                            "doc_number": doc_num if doc_num else "Mới cập nhật",
                            "title": title,
                            "issued_date": issued_date,
                            "effective_date": issued_date,
                            "issuing_body": "Chính phủ / Bộ Tài chính",
                            "source_url": link
                        })
    except Exception as e:
        print(f"[Cảnh báo] Không thể kết nối vanban.chinhphu.vn: {e}")
    return found

def fetch_mof_docs():
    """Quét tin văn bản mới từ Cổng thông tin Bộ Tài chính"""
    url = "https://mof.gov.vn/webcenter/portal/btcvn/pages_r/l/van-ban-moi"
    found = []
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            for a in soup.find_all("a", href=True):
                text = a.get_text(strip=True)
                if len(text) > 25 and any(kw in text.lower() for kw in TAX_KEYWORDS):
                    match = re.search(r'(\d+/\d{4}/[A-ZĐ-]+)', text)
                    doc_num = match.group(1) if match else "VB-BTC-2026"
                    found.append({
                        "doc_number": doc_num,
                        "title": text,
                        "issued_date": datetime.now().strftime("%Y-%m-%d"),
                        "effective_date": datetime.now().strftime("%Y-%m-%d"),
                        "issuing_body": "Bộ Tài chính",
                        "source_url": a["href"] if a["href"].startswith("http") else "https://mof.gov.vn" + a["href"]
                    })
    except Exception as e:
        print(f"[Cảnh báo] Không thể kết nối mof.gov.vn: {e}")
    return found

def run_hourly_sync():
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"\n[{now_str}] Bắt đầu quét tự động văn bản pháp luật thuế mới...")
    
    docs = fetch_chinhphu_docs() + fetch_mof_docs()
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    
    # Đảm bảo bảng tồn tại
    c.execute('''
        CREATE TABLE IF NOT EXISTS legal_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_number TEXT NOT NULL,
            title TEXT NOT NULL,
            tax_category TEXT NOT NULL,
            issuing_body TEXT,
            issued_date TEXT,
            effective_date TEXT,
            status TEXT DEFAULT 'Còn hiệu lực',
            content TEXT NOT NULL,
            file_hash TEXT UNIQUE,
            created_at TEXT
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS update_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            checked_at TEXT,
            query_topic TEXT,
            new_docs_count INTEGER,
            summary_result TEXT
        )
    ''')
    
    added_count = 0
    for d in docs:
        f_hash = hashlib.sha256(f"{d['doc_number']}_{d['title']}".encode("utf-8")).hexdigest()
        tax_cat = classify_tax_topic(d["title"])
        content_body = (
            f"Văn bản tự động cập nhật lúc {now_str}.\n"
            f"Số hiệu: {d['doc_number']}\n"
            f"Trích yếu: {d['title']}\n"
            f"Nguồn chính thức: {d['source_url']}\n"
            f"Ghi chú: Vui lòng bấm nút 'Phân tích bằng AI' hoặc tải toàn văn PDF tại link nguồn trên để xem chi tiết từng điều khoản."
        )
        try:
            c.execute('''
                INSERT INTO legal_documents (doc_number, title, tax_category, issuing_body, issued_date, effective_date, status, content, file_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'Mới cập nhật', ?, ?, ?)
            ''', (d["doc_number"], d["title"], tax_cat, d["issuing_body"], d["issued_date"], d["effective_date"], content_body, f_hash, now_str))
            added_count += 1
        except sqlite3.IntegrityError:
            pass  # Đã tồn tại trong kho
            
    summary = f"Quét thành công {len(docs)} văn bản thuế trên cổng Chính phủ & Bộ Tài chính. Thêm mới {added_count} văn bản chưa có trong kho."
    c.execute("INSERT INTO update_logs (checked_at, query_topic, new_docs_count, summary_result) VALUES (?, ?, ?, ?)",
              (now_str, "Quét tự động định kỳ (Chính phủ & Bộ Tài chính)", added_count, summary))
    conn.commit()
    conn.close()
    print(f"[{now_str}] Hoàn tất! Thêm mới {added_count} văn bản.")

if __name__ == "__main__":
    # Chạy ngay lần đầu tiên khi khởi động
    run_hourly_sync()
    # Lập lịch tự động chạy mỗi 1 giờ (60 phút)
    schedule.every(1).hours.do(run_hourly_sync)
    print("=== ROBOT CẬP NHẬT PHÁP LUẬT THUẾ ĐANG CHẠY NGẦM (TỰ ĐỘNG QUÉT MỖI 1 GIỜ) ===")
    while True:
        schedule.run_pending()
        time.sleep(30)