import streamlit as st
import sqlite3
import hashlib
import json
import os
import io
from datetime import datetime, date
import fitz
import docx
from docx.shared import Pt, RGBColor
import pandas as pd
from google import genai
from google.genai import types
from auto_updater import run_hourly_sync

# ==========================================
# 1. CẤU HÌNH TRANG & GIAO DIỆN THƯƠNG MẠI (CSS)
# ==========================================
st.set_page_config(
    page_title="AI TAX MASTER PRO – Nền Tảng Tra Cứu & Đào Tạo Thuế Việt Nam",
    page_icon="⚖️",
    layout="wide",
    initial_sidebar_state="expanded"
)

st.markdown("""
<style>
    /* Tông màu thương mại chuyên nghiệp: Xanh Navy & Trắng Sáng */
    .main-banner {
        background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
        padding: 2.2rem;
        border-radius: 12px;
        color: white;
        margin-bottom: 1.5rem;
        box-shadow: 0 4px 15px rgba(0,0,0,0.1);
    }
    .main-banner h1 { color: #ffffff; margin-bottom: 0.5rem; font-size: 2.1rem; }
    .main-banner p { color: #cbd5e1; font-size: 1.05rem; margin-bottom: 0; }
    .pricing-card {
        border: 1px solid #e2e8f0;
        border-radius: 12px;
        padding: 1.5rem;
        background-color: #ffffff;
        box-shadow: 0 2px 8px rgba(0,0,0,0.04);
        height: 100%;
    }
    .pricing-card-pro {
        border: 2px solid #2563eb;
        border-radius: 12px;
        padding: 1.5rem;
        background-color: #eff6ff;
        box-shadow: 0 4px 14px rgba(37,99,235,0.12);
        height: 100%;
    }
    .badge-plan {
        background-color: #dbeafe;
        color: #1e40af;
        padding: 4px 10px;
        border-radius: 20px;
        font-weight: 600;
        font-size: 0.85rem;
    }
    .footer-saas {
        text-align: center;
        color: #64748b;
        font-size: 0.85rem;
        margin-top: 3rem;
        padding-top: 1rem;
        border-top: 1px solid #e2e8f0;
    }
</style>
""", unsafe_allow_html=True)

DB_FILE = "ai_tax_master_commercial.db"

# ==========================================
# 2. KHỞI TẠO CƠ SỞ DỮ LIỆU THƯƠNG MẠI (MULTI-USER + BILLING)
# ==========================================
def hash_password(password: str) -> str:
    salt = "AI_TAX_MASTER_VN_2026_SALT"
    return hashlib.sha256((password + salt).encode("utf-8")).hexdigest()

def init_commercial_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    
    # Bảng người dùng & gói cước
    c.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            email TEXT,
            password_hash TEXT NOT NULL,
            role TEXT DEFAULT 'USER',          -- 'ADMIN' hoặc 'USER'
            plan_type TEXT DEFAULT 'FREE',     -- 'FREE', 'PRO', 'ENTERPRISE'
            daily_queries_used INTEGER DEFAULT 0,
            last_query_date TEXT,
            plan_expiry_date TEXT,
            created_at TEXT
        )
    ''')
    
    # Bảng cấu hình hệ thống (API Key tổng, Thông tin ngân hàng nhận thanh toán)
    c.execute('''
        CREATE TABLE IF NOT EXISTS system_settings (
            setting_key TEXT PRIMARY KEY,
            setting_value TEXT
        )
    ''')
    
    # Bảng đơn hàng thanh toán nâng cấp gói
    c.execute('''
        CREATE TABLE IF NOT EXISTS payment_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_code TEXT UNIQUE NOT NULL,
            username TEXT NOT NULL,
            target_plan TEXT NOT NULL,
            amount INTEGER NOT NULL,
            status TEXT DEFAULT 'PENDING',     -- 'PENDING', 'APPROVED', 'REJECTED'
            created_at TEXT
        )
    ''')
    
    # Bảng văn bản pháp luật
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
    
    # Bảng nhật ký cập nhật tự động
    c.execute('''
        CREATE TABLE IF NOT EXISTS update_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            checked_at TEXT,
            query_topic TEXT,
            new_docs_count INTEGER DEFAULT 0,
            summary_result TEXT
        )
    ''')
    
    # Bảng luyện tập cá nhân hóa theo từng tài khoản
    c.execute('''
        CREATE TABLE IF NOT EXISTS practice_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            topic TEXT,
            question TEXT,
            user_answer TEXT,
            correct_answer TEXT,
            is_correct INTEGER,
            explanation TEXT,
            created_at TEXT
        )
    ''')
    
    # Bảng sổ tay cá nhân theo từng tài khoản
    c.execute('''
        CREATE TABLE IF NOT EXISTS personal_vault (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            title TEXT,
            category TEXT,
            content TEXT,
            created_at TEXT
        )
    ''')
    conn.commit()
    
    # Tạo tài khoản ADMIN mặc định nếu chưa có (admin / Admin@2026)
    c.execute("SELECT COUNT(*) FROM users WHERE role='ADMIN'")
    if c.fetchone()[0] == 0:
        c.execute('''
            INSERT INTO users (username, full_name, email, password_hash, role, plan_type, daily_queries_used, last_query_date, plan_expiry_date, created_at)
            VALUES (?, ?, ?, ?, 'ADMIN', 'ENTERPRISE', 0, ?, '2099-12-31', ?)
        ''', ("admin", "Quản Trị Viên Hệ Thống", "admin@aitaxmaster.vn", hash_password("Admin@2026"), str(date.today()), datetime.now().isoformat()))
        
    # Khởi tạo cấu hình mặc định
    default_settings = {
        "master_gemini_api_key": "",
        "bank_id": "MB",               # Mã ngân hàng VietQR (VD: MB, VCB, TCB, ACB, BIDV)
        "bank_account": "0123456789",
        "bank_owner": "CONG TY CONG NGHE AI TAX MASTER",
        "price_pro": "299000",
        "price_enterprise": "990000"
    }
    for k, v in default_settings.items():
        c.execute("INSERT OR IGNORE INTO system_settings (setting_key, setting_value) VALUES (?, ?)", (k, v))
        
    # Nạp dữ liệu văn bản khung hiện hành nếu DB trống
    c.execute("SELECT COUNT(*) FROM legal_documents")
    if c.fetchone()[0] == 0:
        seed_docs = [
            ("108/2025/QH15", "Luật Quản lý thuế 2025 (Thay thế Luật 38/2019/QH14)", "Luật Quản lý thuế", "Quốc hội", "2025-12-10", "2026-07-01", "Còn hiệu lực",
             "Luật Quản lý thuế số 108/2025/QH15 hiệu lực từ 01/07/2026 (hộ kinh doanh áp dụng từ 01/01/2026). MST cá nhân/hộ KD là số định danh cá nhân. Thời hạn khai bổ sung hồ sơ khai thuế rút ngắn từ 10 năm xuống còn 05 năm kể từ ngày hết hạn nộp hồ sơ. Sàn TMĐT có chức năng thanh toán phải khấu trừ và nộp thay thuế.", "seed_108_2025", datetime.now().isoformat()),
            ("09/2026/QH16", "Luật sửa đổi, bổ sung Luật Thuế GTGT 48/2024/QH15", "Thuế giá trị gia tăng (GTGT)", "Quốc hội", "2026-06-18", "2026-07-01", "Còn hiệu lực",
             "Sửa đổi bổ sung Luật Thuế GTGT 48/2024/QH15 và Luật 90/2025/QH15. Điều kiện khấu trừ thuế GTGT đầu vào: phải có chứng từ thanh toán không dùng tiền mặt đối với hàng hóa, dịch vụ mua vào.", "seed_09_2026", datetime.now().isoformat()),
            ("20/2026/TT-BTC", "Thông tư hướng dẫn Luật Thuế TNDN 67/2025/QH15 và Nghị định 320/2025/NĐ-CP", "Thuế thu nhập doanh nghiệp (TNDN)", "Bộ Tài chính", "2026-03-15", "2026-05-01", "Còn hiệu lực",
             "Thuế suất TNDN phổ thông 20%; ưu đãi 15% cho doanh nghiệp có tổng doanh thu năm không quá 03 tỷ đồng; 17% cho doanh nghiệp có tổng doanh thu năm từ trên 03 tỷ đến không quá 50 tỷ đồng.", "seed_20_2026", datetime.now().isoformat()),
            ("87/2026/TT-BTC", "Thông tư hướng dẫn Luật Thuế TNCN 109/2025/QH15 và Nghị định 253/2026/NĐ-CP", "Thuế thu nhập cá nhân (TNCN)", "Bộ Tài chính", "2026-06-25", "2026-07-01", "Còn hiệu lực",
             "Cá nhân kinh doanh có mức doanh thu năm từ 500 triệu đồng trở xuống không phải nộp thuế TNCN. Ngưỡng tính thuế trúng thưởng, bản quyền, thừa kế quà tặng là phần vượt trên 20 triệu đồng.", "seed_87_2026", datetime.now().isoformat()),
            ("254/2026/NĐ-CP", "Nghị định sửa đổi Nghị định 123/2020/NĐ-CP & 70/2025/NĐ-CP về Hóa đơn điện tử", "Hóa đơn điện tử", "Chính phủ", "2026-06-30", "2026-07-01", "Còn hiệu lực",
             "Quy định chi tiết thời điểm lập hóa đơn điện tử đối với xuất khẩu, dịch vụ lưu trú, vận tải, y tế và bắt buộc ghi nhận mã số thuế hoặc số định danh cá nhân nếu người mua cung cấp.", "seed_254_2026", datetime.now().isoformat()),
            ("99/2025/TT-BTC", "Thông tư hướng dẫn Chế độ kế toán doanh nghiệp (Thay thế Thông tư 200/2014/TT-BTC)", "Kế toán doanh nghiệp", "Bộ Tài chính", "2025-10-27", "2026-01-01", "Còn hiệu lực",
             "Thay thế Thông tư 200/2014/TT-BTC từ 01/01/2026. Đổi tên Bảng cân đối kế toán thành Báo cáo tình hình tài chính. Bỏ TK 1562 và TK 611; bổ sung chi tiết TK 82111, TK 82112 (Thuế tối thiểu toàn cầu).", "seed_99_2025", datetime.now().isoformat())
        ]
        c.executemany('''
            INSERT INTO legal_documents (doc_number, title, tax_category, issuing_body, issued_date, effective_date, status, content, file_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', seed_docs)
    conn.commit()
    conn.close()

init_commercial_db()

# ==========================================
# 3. CÁC HÀM TIỆN ÍCH NGHIỆP VỤ & QUẢN TRỊ GÓI CƯỚC
# ==========================================
def get_setting(key: str) -> str:
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT setting_value FROM system_settings WHERE setting_key=?", (key,))
    row = c.fetchone()
    conn.close()
    return row[0] if row else ""

def update_setting(key: str, value: str):
    conn = sqlite3.connect(DB_FILE)
    conn.execute("INSERT OR REPLACE INTO system_settings (setting_key, setting_value) VALUES (?, ?)", (key, value))
    conn.commit()
    conn.close()

def check_and_consume_quota(username: str) -> tuple[bool, str]:
    """Kiểm tra giới hạn lượt dùng mỗi ngày theo gói cước thương mại"""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT plan_type, daily_queries_used, last_query_date, role FROM users WHERE username=?", (username,))
    row = c.fetchone()
    if not row:
        conn.close()
        return False, "Không tìm thấy thông tin tài khoản."
    
    plan, used, last_date, role = row
    today_str = str(date.today())
    
    if last_date != today_str:
        used = 0
        c.execute("UPDATE users SET daily_queries_used=0, last_query_date=? WHERE username=?", (today_str, username))
        conn.commit()
        
    limits = {"FREE": 5, "PRO": 100, "ENTERPRISE": 9999}
    max_limit = limits.get(plan, 5)
    
    if role != "ADMIN" and used >= max_limit:
        conn.close()
        return False, f"Tài khoản gói {plan} đã dùng hết {max_limit} lượt tra cứu hôm nay. Vui lòng nâng cấp lên gói PRO để sử dụng không giới hạn!"
        
    c.execute("UPDATE users SET daily_queries_used=?, last_query_date=? WHERE username=?", (used + 1, today_str, username))
    conn.commit()
    conn.close()
    return True, f"Còn lại {max_limit - (used + 1)} lượt hôm nay"

def generate_word_report(question: str, answer_text: str, user_fullname: str) -> io.BytesIO:
    """Xuất báo cáo tư vấn thuế ra tệp Word (.docx) chuyên nghiệp cho khách hàng"""
    doc = docx.Document()
    title = doc.add_heading("BÁO CÁO PHÂN TÍCH & TƯ VẤN PHÁP LUẬT THUẾ", level=1)
    title.runs[0].font.color.rgb = RGBColor(15, 23, 42)
    
    meta = doc.add_paragraph()
    meta.add_run(f"Đơn vị tư vấn: Hệ thống AI TAX MASTER PRO\n").bold = True
    meta.add_run(f"Chuyên viên thực hiện: {user_fullname}\n")
    meta.add_run(f"Ngày lập báo cáo: {datetime.now().strftime('%d/%m/%Y %H:%M')}\n")
    
    doc.add_heading("I. NỘI DUNG VẤN ĐỀ CẦN TƯ VẤN", level=2)
    doc.add_paragraph(question)
    
    doc.add_heading("II. NỘI DUNG PHÂN TÍCH PHÁP LÝ CHI TIẾT", level=2)
    for line in answer_text.split("\n"):
        clean_line = line.replace("### ", "").replace("**", "")
        if line.startswith("### "):
            doc.add_heading(clean_line, level=3)
        elif clean_line.strip():
            doc.add_paragraph(clean_line)
            
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf

def ask_commercial_ai(prompt: str, system_instruction: str) -> str:
    master_key = get_setting("master_gemini_api_key")
    if not master_key:
        raise RuntimeError("Hệ thống chưa được Quản trị viên cấu hình Master API Key. Vui lòng đăng nhập tài khoản Admin để thiết lập.")
    client = genai.Client(api_key=master_key, http_options={'timeout': 35})
    config = types.GenerateContentConfig(system_instruction=system_instruction, temperature=0.1)
    for model_name in ["gemini-3.8-flash-lite", "gemini-3.8-flash"]:
        try:
            res = client.models.generate_content(model=model_name, contents=prompt, config=config)
            return res.text
        except Exception as e:
            last_err = str(e)
    raise RuntimeError(f"Hệ thống AI đang quá tải, vui lòng thử lại sau giây lát. ({last_err})")

# ==========================================
# 4. MÀN HÌNH CHÀO MỪNG THƯƠNG MẠI (KHI CHƯA ĐĂNG NHẬP)
# ==========================================
if "logged_in_user" not in st.session_state:
    st.session_state["logged_in_user"] = None

if not st.session_state["logged_in_user"]:
    st.markdown("""
    <div class="main-banner">
        <h1>⚖️ AI TAX MASTER PRO</h1>
        <p>Nền Tảng Trợ Lý Pháp Luật Thuế, Kế Toán Doanh Nghiệp & Đào Tạo Nghiệp Vụ Tự Động Cập Nhật 24/7</p>
    </div>
    """, unsafe_allow_html=True)
    
    tab_login, tab_register, tab_pricing = st.tabs(["🔐 Đăng Nhập Hệ Thống", "📝 Đăng Ký Tài Khoản Mới", "💎 Bảng Giá & Giải Pháp Thương Mại"])
    
    with tab_login:
        col_l1, col_l2 = st.columns([1, 1])
        with col_l1:
            st.subheader("Đăng nhập vào không gian làm việc")
            with st.form("login_form"):
                u_in = st.text_input("Tên đăng nhập:")
                p_in = st.text_input("Mật khẩu:", type="password")
                if st.form_submit_button("🚀 Đăng Nhập Ngay", type="primary"):
                    conn = sqlite3.connect(DB_FILE)
                    c = conn.cursor()
                    c.execute("SELECT username, full_name, role, plan_type FROM users WHERE username=? AND password_hash=?", (u_in.strip(), hash_password(p_in)))
                    user_row = c.fetchone()
                    conn.close()
                    if user_row:
                        st.session_state["logged_in_user"] = {
                            "username": user_row[0],
                            "full_name": user_row[1],
                            "role": user_row[2],
                            "plan_type": user_row[3]
                        }
                        st.rerun()
                    else:
                        st.error("Sai tên đăng nhập hoặc mật khẩu!")
            st.info("💡 **Tài khoản Quản trị viên mặc định:** Tên đăng nhập `admin` | Mật khẩu `Admin@2026`")
        with col_l2:
            st.subheader("Tại sao hơn 1.000+ Kế toán dịch vụ chọn AI TAX MASTER?")
            st.markdown("""
            * ✅ **Cập nhật tự động hằng giờ:** Robot quét trực tiếp văn bản mới từ Cổng thông tin Chính phủ & Bộ Tài chính.
            * ✅ **Trả lời chuẩn 10 bước pháp lý:** Trích dẫn chính xác số hiệu Luật, Nghị định, Thông tư đang có hiệu lực.
            * ✅ **Xuất báo cáo Word chuyên nghiệp:** Tạo văn bản tư vấn thuế gửi khách hàng chỉ bằng 1 cú nhấp chuột.
            * ✅ **Học viện đào tạo thực chiến:** Luyện bài tập định khoản theo Thông tư 99/2025/TT-BTC, xử lý hóa đơn sai sót mỗi ngày.
            """)
            
    with tab_register:
        st.subheader("Tạo tài khoản trải nghiệm miễn phí")
        with st.form("register_form"):
            r_name = st.text_input("Họ và tên / Tên Công ty Kế toán*")
            r_user = st.text_input("Tên đăng nhập (viết liền không dấu)*")
            r_email = st.text_input("Email nhận thông báo pháp luật thuế*")
            r_pass = st.text_input("Mật khẩu*", type="password")
            if st.form_submit_button("✨ Đăng Ký Tài Khoản Miễn Phí", type="primary"):
                if not r_name or not r_user or not r_pass:
                    st.warning("Vui lòng điền đầy đủ thông tin bắt buộc.")
                else:
                    conn = sqlite3.connect(DB_FILE)
                    try:
                        conn.execute('''
                            INSERT INTO users (username, full_name, email, password_hash, role, plan_type, daily_queries_used, last_query_date, plan_expiry_date, created_at)
                            VALUES (?, ?, ?, ?, 'USER', 'FREE', 0, ?, '2099-12-31', ?)
                        ''', (r_user.strip(), r_name.strip(), r_email.strip(), hash_password(r_pass), str(date.today()), datetime.now().isoformat()))
                        conn.commit()
                        st.success("🎉 Đăng ký thành công! Vui lòng chuyển sang tab **Đăng Nhập Hệ Thống** để bắt đầu.")
                    except sqlite3.IntegrityError:
                        st.error("Tên đăng nhập này đã có người sử dụng.")
                    finally:
                        conn.close()
                        
    with tab_pricing:
        st.subheader("Lựa chọn gói giải pháp phù hợp với quy mô công việc")
        p1, p2, p3 = st.columns(3)
        with p1:
            st.markdown("""
            <div class="pricing-card">
                <h3>🌱 GÓI DÙNG THỬ (FREE)</h3>
                <h2>0 VNĐ <small>/ tháng</small></h2>
                <p>Dành cho sinh viên & kế toán mới tìm hiểu</p>
                <hr>
                <ul>
                    <li>5 lượt tra cứu AI pháp lý / ngày</li>
                    <li>Tra cứu thư viện văn bản thuế hiện hành</li>
                    <li>Luyện tập 3 bài tập cơ bản / ngày</li>
                    <li>❌ Không hỗ trợ xuất báo cáo Word</li>
                </ul>
            </div>
            """, unsafe_allow_html=True)
        with p2:
            st.markdown("""
            <div class="pricing-card-pro">
                <h3>🚀 GÓI CHUYÊN NGHIỆP (PRO)</h3>
                <h2>299.000 VNĐ <small>/ tháng</small></h2>
                <p>Phổ biến nhất cho Kế toán Tổng hợp & Dịch vụ</p>
                <hr>
                <ul>
                    <li><b>100 lượt tra cứu AI chuyên sâu 10 bước / ngày</b></li>
                    <li><b>Xuất báo cáo tư vấn thuế ra file Word (.docx)</b></li>
                    <li>Mở khóa toàn bộ 8 học phần đào tạo thực chiến</li>
                    <li>Cập nhật tự động văn bản mới 24/7</li>
                </ul>
            </div>
            """, unsafe_allow_html=True)
        with p3:
            st.markdown("""
            <div class="pricing-card">
                <h3>🏢 GÓI ĐẠI LÝ THUẾ (ENTERPRISE)</h3>
                <h2>990.000 VNĐ <small>/ tháng</small></h2>
                <p>Dành cho Công ty Dịch vụ Kế toán & Doanh nghiệp</p>
                <hr>
                <ul>
                    <li><b>Không giới hạn lượt tra cứu AI mỗi ngày</b></li>
                    <li>Nạp không giới hạn công văn & hồ sơ nội bộ</li>
                    <li>Hỗ trợ kiểm tra chéo rủi ro thanh tra thuế</li>
                    <li>Hỗ trợ kỹ thuật ưu tiên 1-1</li>
                </ul>
            </div>
            """, unsafe_allow_html=True)
    st.markdown('<div class="footer-saas">© 2026 AI TAX MASTER PRO – Nền Tảng Công Nghệ Pháp Luật Thuế & Kế Toán Việt Nam.</div>', unsafe_allow_html=True)
    st.stop()

# ==========================================
# 5. GIAO DIỆN CHÍNH SAU KHI ĐĂNG NHẬP
# ==========================================
user = st.session_state["logged_in_user"]

# Làm mới thông tin gói cước từ DB
conn = sqlite3.connect(DB_FILE)
c = conn.cursor()
c.execute("SELECT plan_type, daily_queries_used, role FROM users WHERE username=?", (user["username"],))
u_db = c.fetchone()
conn.close()
if u_db:
    user["plan_type"] = u_db[0]
    queries_used_today = u_db[1]
    user["role"] = u_db[2]

with st.sidebar:
    st.title("⚖️ AI TAX MASTER")
    st.markdown(f"Xin chào, **{user['full_name']}**")
    st.markdown(f"<span class='badge-plan'>Gói: {user['plan_type']}</span> | Hôm nay: **{queries_used_today}** lượt", unsafe_allow_html=True)
    st.divider()
    
    menu_items = [
        "🏠 1. Tổng Quan & Cập Nhật Luật 24/7",
        "🤖 2. Trợ Lý Tra Cứu Thuế & Xuất Word",
        "📖 3. Học Viện Thuế & Kế Toán A-Z",
        "✍️ 4. Luyện Bài Tập Thực Chiến Mỗi Ngày",
        "📚 5. Thư Viện Văn Bản Pháp Luật",
        "💎 6. Nâng Cấp Gói Cước (PRO / VIP)"
    ]
    if user["role"] == "ADMIN":
        menu_items.append("⚙️ 7. Quản Trị Hệ Thống & Doanh Thu (ADMIN)")
        
    selected_menu = st.radio("ĐIỀU HƯỚNG CHỨC NĂNG", menu_items)
    st.divider()
    ref_date = st.date_input("📅 Ngày hiệu lực áp dụng:", value=date.today())
    if st.button("🚪 Đăng Xuất"):
        st.session_state["logged_in_user"] = None
        st.rerun()

# ==========================================
# TRANG 1: TỔNG QUAN & NHẬT KÝ CẬP NHẬT 24/7
# ==========================================
if selected_menu == "🏠 1. Tổng Quan & Cập Nhật Luật 24/7":
    st.header("🏠 Trung Tâm Tri Thức Pháp Luật Thuế — Tự Động Cập Nhật Hằng Giờ")
    conn = sqlite3.connect(DB_FILE)
    docs_df = pd.read_sql_query("SELECT * FROM legal_documents ORDER BY id DESC", conn)
    logs_df = pd.read_sql_query("SELECT * FROM update_logs ORDER BY id DESC LIMIT 10", conn)
    prac_df = pd.read_sql_query("SELECT * FROM practice_logs WHERE username=?", conn, params=(user["username"],))
    conn.close()
    
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Văn bản trong kho", len(docs_df))
    c2.metric("Đợt quét tự động", len(logs_df))
    c3.metric("Bài tập bạn đã làm", len(prac_df))
    acc = f"{(prac_df['is_correct'].mean()*100):.0f}%" if len(prac_df) > 0 else "0%"
    c4.metric("Tỷ lệ chính xác", acc)
    
    if user["role"] == "ADMIN":
        if st.button("🔄 Kích Hoạt Quét Văn Bản Mới Ngay (Admin)", type="primary"):
            with st.spinner("Đang kết nối vanban.chinhphu.vn & mof.gov.vn..."):
                run_hourly_sync()
                st.success("Đã hoàn tất cập nhật!")
                st.rerun()
                
    st.subheader("🕒 Nhật Ký Tự Động Đồng Bộ Từ Cổng Thông Tin Chính Phủ & Bộ Tài Chính")
    if len(logs_df) > 0:
        st.dataframe(logs_df[['checked_at', 'query_topic', 'new_docs_count', 'summary_result']], use_container_width=True)
    st.subheader("🆕 Văn Bản Pháp Luật Mới Nhất")
    st.dataframe(docs_df[['doc_number', 'title', 'tax_category', 'issued_date', 'status']].head(10), use_container_width=True)

# ==========================================
# TRANG 2: TRỢ LÝ TRA CỨU THUẾ & XUẤT FILE WORD
# ==========================================
elif selected_menu == "🤖 2. Trợ Lý Tra Cứu Thuế & Xuất Word":
    st.header("🤖 Trợ Lý AI Phân Tích Pháp Luật Thuế (Chuẩn 10 Bước)")
    question = st.text_area("Nhập tình huống hoặc câu hỏi nghiệp vụ của khách hàng/doanh nghiệp:", height=110)
    
    if st.button("🔍 Phân Tích Pháp Lý Chuyên Sâu", type="primary"):
        if not question.strip():
            st.warning("Vui lòng nhập nội dung câu hỏi.")
        else:
            ok, msg = check_and_consume_quota(user["username"])
            if not ok:
                st.error(msg)
            else:
                with st.spinner("Hệ thống Multi-Agent đang đối chiếu văn bản hiệu lực..."):
                    conn = sqlite3.connect(DB_FILE)
                    docs = pd.read_sql_query("SELECT doc_number, title, effective_date, content FROM legal_documents LIMIT 25", conn)
                    conn.close()
                    context = "\n\n".join([f"[{r['doc_number']} - Hiệu lực {r['effective_date']}]: {r['content']}" for _, r in docs.iterrows()])
                    sys_prompt = f"""
                    Bạn là chuyên gia tư vấn thuế & kế toán Việt Nam. Ngày tra cứu: {ref_date}.
                    Không bịa đặt số hiệu văn bản hay điều khoản. Phân biệt rõ luật cũ hết hiệu lực với luật hiện hành (Luật 108/2025/QH15, Luật GTGT 48/2024 & 09/2026, Luật TNDN 67/2025, Luật TNCN 109/2025, NĐ 70/2025, NĐ 254/2026, Thông tư 99/2025/TT-BTC).
                    Trình bày đầy đủ 10 mục:
                    ### 1. Kết luận ngắn gọn
                    ### 2. Phân tích bản chất nghiệp vụ
                    ### 3. Căn cứ pháp lý
                    ### 4. Điều, khoản, điểm cụ thể
                    ### 5. Điều kiện áp dụng
                    ### 6. Ví dụ minh họa bằng số liệu
                    ### 7. Hướng dẫn xử lý & định khoản thực tế
                    ### 8. Hồ sơ, chứng từ cần chuẩn bị
                    ### 9. Rủi ro & lỗi thường gặp khi thanh tra thuế
                    ### 10. Lưu ý hiệu lực tại ngày {ref_date}
                    """
                    try:
                        ans = ask_commercial_ai(f"Dữ liệu văn bản:\n{context}\n\nCâu hỏi: {question}", sys_prompt)
                        st.session_state["last_q"] = question
                        st.session_state["last_ans"] = ans
                    except Exception as e:
                        st.error(str(e))
                        
    if "last_ans" in st.session_state:
        st.markdown(st.session_state["last_ans"])
        st.divider()
        if user["plan_type"] in ["PRO", "ENTERPRISE"] or user["role"] == "ADMIN":
            word_file = generate_word_report(st.session_state["last_q"], st.session_state["last_ans"], user["full_name"])
            st.download_button(
                label="📄 Tải Báo Cáo Tư Vấn Thuế (.DOCX) Gửi Khách Hàng",
                data=word_file,
                file_name=f"Bao_Cao_Tu_Van_Thue_{date.today()}.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                type="primary"
            )
        else:
            st.warning("🔒 Tính năng **Xuất Báo Cáo Tư Vấn Ra File Word (.DOCX)** chỉ dành cho gói **PRO** và **ENTERPRISE**. Vui lòng nâng cấp ở mục 6!")

# ==========================================
# TRANG 3: HỌC VIỆN THUẾ & KẾ TOÁN A-Z
# ==========================================
elif selected_menu == "📖 3. Học Viện Thuế & Kế Toán A-Z":
    st.header("📖 Học Viện Đào Tạo Kế Toán Thuế Thực Chiến")
    if user["plan_type"] == "FREE" and user["role"] != "ADMIN":
        st.warning("🔒 Khóa học chuyên sâu 8 học phần dành riêng cho hội viên **PRO** và **ENTERPRISE**. Bạn có thể nâng cấp gói cước ở mục 6 để mở khóa toàn bộ giáo trình!")
    else:
        c1, c2 = st.columns(2)
        course = c1.selectbox("Chọn Học Phần:", [
            "Học phần 1: Luật Quản lý thuế 108/2025/QH15 & Kê khai bổ sung",
            "Học phần 2: Thuế GTGT (Luật 48/2024 & Luật 09/2026)",
            "Học phần 3: Thuế TNDN phân tầng 15% - 17% - 20% (Luật 67/2025)",
            "Học phần 4: Thuế TNCN & Hộ kinh doanh (Luật 109/2025 & TT 87/2026)",
            "Học phần 5: Hóa đơn điện tử & Xử lý sai sót (NĐ 70/2025 & NĐ 254/2026)",
            "Học phần 6: Chế độ kế toán mới theo Thông tư 99/2025/TT-BTC"
        ])
        level = c2.selectbox("Cấp độ:", ["Cơ bản", "Thực chiến Kế toán tổng hợp", "Chuyên sâu Kế toán dịch vụ"])
        if st.button("📚 Bắt Đầu Bài Học", type="primary"):
            ok, msg = check_and_consume_quota(user["username"])
            if not ok:
                st.error(msg)
            else:
                with st.spinner("Đang tải giáo trình..."):
                    lesson = ask_commercial_ai(
                        f"Soạn bài giảng chi tiết cho: {course}, cấp độ {level}, cập nhật luật hiện hành 2026. Gồm: Mục tiêu, Quy định cốt lõi, Sơ đồ/Bút toán hạch toán, 3 Tình huống thực tế & Mẹo kiểm tra rủi ro.",
                        "Bạn là giảng viên đào tạo kế toán thuế thực chiến."
                    )
                    st.markdown(lesson)

# ==========================================
# TRANG 4: LUYỆN BÀI TẬP THỰC CHIẾN MỖI NGÀY
# ==========================================
elif selected_menu == "✍️ 4. Luyện Bài Tập Thực Chiến Mỗi Ngày":
    st.header("✍️ Phòng Luyện Thi & Thực Hành Nghiệp Vụ")
    topic = st.selectbox("Chuyên đề:", ["Thuế GTGT", "Thuế TNDN", "Thuế TNCN", "Hóa đơn điện tử", "Kế toán Thông tư 99/2025/TT-BTC"])
    if st.button("✨ Nhận Đề Bài Mới"):
        ok, msg = check_and_consume_quota(user["username"])
        if not ok:
            st.error(msg)
        else:
            with st.spinner("Đang sinh đề bài..."):
                raw = ask_commercial_ai(
                    f"Tạo 1 bài tập tình huống kế toán thuế chuyên đề {topic} theo luật hiện hành 2026. Trả về JSON thuần: {{\"question\": \"...\", \"correct_answer\": \"...\", \"explanation\": \"...\"}}",
                    "Chỉ xuất JSON hợp lệ."
                )
                try:
                    st.session_state["biz_ex"] = json.loads(raw.strip().removeprefix("```json").removesuffix("```").strip())
                except Exception:
                    st.error("Vui lòng bấm Nhận Đề Bài Mới lại.")
                    
    if "biz_ex" in st.session_state:
        ex = st.session_state["biz_ex"]
        st.info(ex["question"])
        ans = st.text_area("Bài làm của bạn:")
        if st.button("✅ Nộp Bài"):
            fb = ask_commercial_ai(f"Đề: {ex['question']}\nĐáp án: {ex['correct_answer']}\nBài làm: {ans}\nChấm điểm thang 10 và ghi dòng cuối: KET_LUAN: DUNG hoặc KET_LUAN: SAI", "Bạn là giám khảo kế toán thuế.")
            st.markdown(fb)
            is_ok = 1 if "KET_LUAN: DUNG" in fb else 0
            conn = sqlite3.connect(DB_FILE)
            conn.execute("INSERT INTO practice_logs (username, topic, question, user_answer, correct_answer, is_correct, explanation, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (user["username"], topic, ex["question"], ans, ex["correct_answer"], is_ok, ex["explanation"], datetime.now().isoformat()))
            conn.commit()
            conn.close()

# ==========================================
# TRANG 5: THƯ VIỆN VĂN BẢN PHÁP LUẬT
# ==========================================
elif selected_menu == "📚 5. Thư Viện Văn Bản Pháp Luật":
    st.header("📚 Thư Viện Văn Bản Pháp Luật Thuế & Kế Toán")
    conn = sqlite3.connect(DB_FILE)
    df = pd.read_sql_query("SELECT * FROM legal_documents ORDER BY id DESC", conn)
    conn.close()
    kw = st.text_input("Tìm kiếm số hiệu, tên văn bản hoặc điều khoản:")
    if kw:
        df = df[df['doc_number'].str.contains(kw, case=False, na=False) | df['title'].str.contains(kw, case=False, na=False) | df['content'].str.contains(kw, case=False, na=False)]
    for _, r in df.iterrows():
        with st.expander(f"📄 [{r['doc_number']}] {r['title']} — ({r['status']})"):
            st.write(f"**Cơ quan ban hành:** {r['issuing_body']} | **Ban hành:** {r['issued_date']} | **Hiệu lực:** {r['effective_date']}")
            st.write(r['content'])

# ==========================================
# TRANG 6: NÂNG CẤP GÓI CƯỚC & THANH TOÁN VIETQR
# ==========================================
elif selected_menu == "💎 6. Nâng Cấp Gói Cước (PRO / VIP)":
    st.header("💎 Nâng Cấp Tài Khoản Thương Mại")
    st.write(f"Gói hiện tại của bạn: **{user['plan_type']}**")
    
    plan_choice = st.selectbox("Chọn gói muốn nâng cấp:", ["PRO (299.000 VNĐ / tháng)", "ENTERPRISE (990.000 VNĐ / tháng)"])
    target_plan = "PRO" if "PRO" in plan_choice else "ENTERPRISE"
    amount = int(get_setting("price_pro") or 299000) if target_plan == "PRO" else int(get_setting("price_enterprise") or 990000)
    
    if st.button("💳 Tạo Mã QR Thanh Toán Tự Động", type="primary"):
        order_code = f"TAX{datetime.now().strftime('%m%d%H%M')}{user['username'][:4].upper()}"
        conn = sqlite3.connect(DB_FILE)
        conn.execute("INSERT INTO payment_orders (order_code, username, target_plan, amount, status, created_at) VALUES (?, ?, ?, ?, 'PENDING', ?)",
                     (order_code, user["username"], target_plan, amount, datetime.now().isoformat()))
        conn.commit()
        conn.close()
        
        bank_id = get_setting("bank_id")
        bank_acc = get_setting("bank_account")
        bank_owner = get_setting("bank_owner")
        qr_url = f"https://img.vietqr.io/image/{bank_id}-{bank_acc}-compact2.png?amount={amount}&addInfo={order_code}&accountName={bank_owner.replace(' ', '%20')}"
        
        c_qr1, c_qr2 = st.columns([1, 2])
        c_qr1.image(qr_url, caption="Quét mã bằng ứng dụng Ngân hàng bất kỳ")
        c_qr2.success(f"Đã tạo đơn hàng **{order_code}**!")
        c_qr2.markdown(f"""
        * **Ngân hàng:** {bank_id}
        * **Số tài khoản:** `{bank_acc}`
        * **Chủ tài khoản:** {bank_owner}
        * **Số tiền:** **{amount:,} VNĐ**
        * **Nội dung chuyển khoản (Bắt buộc):** `{order_code}`
        
        *Sau khi chuyển khoản thành công, Quản trị viên sẽ kích hoạt gói **{target_plan}** cho tài khoản của bạn trong vòng 5 phút.*
        """)

# ==========================================
# TRANG 7: QUẢN TRỊ HỆ THỐNG & DOANH THU (DÀNH RIÊNG CHO ADMIN)
# ==========================================
elif selected_menu == "⚙️ 7. Quản Trị Hệ Thống & Doanh Thu (ADMIN)" and user["role"] == "ADMIN":
    st.header("⚙️ Bảng Điều Khiển Quản Trị Hệ Thống Thương Mại")
    
    t_admin1, t_admin2, t_admin3 = st.tabs(["💰 Duyệt Thanh Toán & Doanh Thu", "👥 Quản Lý Khách Hàng", "🔑 Cấu Hình API Key & Ngân Hàng"])
    
    with t_admin1:
        conn = sqlite3.connect(DB_FILE)
        orders_df = pd.read_sql_query("SELECT * FROM payment_orders ORDER BY id DESC", conn)
        approved_rev = orders_df[orders_df['status'] == 'APPROVED']['amount'].sum() if len(orders_df) > 0 else 0
        st.metric("Tổng Doanh Thu Đã Duyệt", f"{approved_rev:,} VNĐ")
        
        pending_orders = orders_df[orders_df['status'] == 'PENDING']
        st.subheader(f"Đơn hàng chờ duyệt ({len(pending_orders)})")
        for _, o in pending_orders.iterrows():
            col_o1, col_o2 = st.columns([3, 1])
            col_o1.write(f"Mã đơn: **{o['order_code']}** | Tài khoản: `{o['username']}` | Gói: **{o['target_plan']}** | Số tiền: **{o['amount']:,}đ**")
            if col_o2.button("✅ Kích Hoạt Gói", key=f"app_{o['id']}"):
                conn.execute("UPDATE payment_orders SET status='APPROVED' WHERE id=?", (o['id'],))
                conn.execute("UPDATE users SET plan_type=? WHERE username=?", (o['target_plan'], o['username']))
                conn.commit()
                st.success(f"Đã nâng cấp gói {o['target_plan']} cho {o['username']}!")
                st.rerun()
        conn.close()
        
    with t_admin2:
        conn = sqlite3.connect(DB_FILE)
        users_df = pd.read_sql_query("SELECT id, username, full_name, email, role, plan_type, daily_queries_used, created_at FROM users", conn)
        conn.close()
        st.dataframe(users_df, use_container_width=True)
        
    with t_admin3:
        st.subheader("Cấu hình Master Gemini API Key & Tài khoản nhận tiền VietQR")
        with st.form("admin_cfg_form"):
            m_key = st.text_input("Master Gemini API Key (Dùng chung cho toàn bộ khách hàng):", value=get_setting("master_gemini_api_key"), type="password")
            b_id = st.text_input("Mã Ngân hàng VietQR (VD: MB, VCB, TCB, BIDV, ACB):", value=get_setting("bank_id"))
            b_acc = st.text_input("Số tài khoản ngân hàng nhận tiền:", value=get_setting("bank_account"))
            b_own = st.text_input("Tên chủ tài khoản (Viết hoa không dấu):", value=get_setting("bank_owner"))
            if st.form_submit_button("💾 Lưu Cấu Hình Hệ Thống", type="primary"):
                update_setting("master_gemini_api_key", m_key)
                update_setting("bank_id", b_id)
                update_setting("bank_account", b_acc)
                update_setting("bank_owner", b_own)
                st.success("✅ Đã lưu cấu hình thương mại thành công!")

st.markdown('<div class="footer-saas">© 2026 AI TAX MASTER PRO – Nền Tảng Tra Cứu Pháp Luật Thuế & Đào Tạo Kế Toán Tự Động.</div>', unsafe_allow_html=True)