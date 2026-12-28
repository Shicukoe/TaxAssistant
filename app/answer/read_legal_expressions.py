"""Chỗ duy nhất đọc biểu thức trong chữ: bỏ dấu, mốc thời gian, ngày, con số, khoảng, dẫn chiếu, nhãn khoản
(docs/architecture.md, Thư mục). Câu hỏi, chữ luật và câu trả lời đọc bằng cùng các biểu thức này — mỗi bước tự viết
biểu thức riêng thì cùng một chữ ("2-11", "khoản 2 Điều 9") được hiểu khác nhau ở từng bước.

Con số và khoảng đọc ra **giá trị** (find_quantities, find_ranges) để so theo giá trị, không so chuỗi: "15 triệu" =
"15.000.000 đồng"; "từ trên 20 triệu đồng đến 50 triệu đồng" là khoảng (20.000.000, 50.000.000] đồng.

Chạy bài tự kiểm: python -m app.answer.read_legal_expressions --check
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

# --- Thời gian ---
# Cụm chỉ thời gian (đã bỏ dấu): "ngày 5/3/2025", "tháng 7 năm 2026", "năm 2026", "2026", "hiện nay", "hiện hành".
TIME_EXPRESSION = re.compile(
    r"\b(?:ngay\s+)?\d{1,2}[/-]\d{1,2}[/-]\d{4}\b|\b(?:ngay|thang|nam|quy|ky)\s+\d{1,4}\b|\b(?:19|20)\d{2}\b"
    r"|\bhien (?:nay|hanh|tai)\b"
)
# Mốc có ghi năm (đã bỏ dấu, đã bỏ số giống năm): "5/3/2025", "15.3.2025", "5 thang 3 nam 2025", "thang 7/2025",
# "quy i nam 2025", "quy 3, 4/2025" (lấy kỳ cuối), "t3/2025", "6 thang dau nam 2025", "7/2025", "nam 2025", "2025",
# "q3/25", "nien do 2024/2025" (lấy năm sau). Thứ tự nhánh: dạng cụ thể hơn đứng trước. Số đứng trước "/" mà không phải tháng
# ("123/2020", "01/2024/hdkt") thì phần sau không phải năm.
YEAR = r"(?:19|20)\d{2}"
PERIOD_NUMBER = r"(?:\d{1,2}|iv|i{1,3})"
SHORT_YEAR = r"\s*/\s*(?P<short_year>[12]\d|3\d)(?![\d/])"  # "q3/25", "thang 12/25" — chỉ sau tháng, quý
TIME_POINT = re.compile(
    rf"(?<![\d/.])(?P<day>\d{{1,2}})(?:[/.-]|\s+thang\s+)(?P<month>\d{{1,2}})(?:[/.-]|\s+(?:nam\s+)?)(?P<day_year>{YEAR})(?![\d/])"
    rf"|\b(?:(?:6|sau) thang|nua) dau nam\s+(?P<half_year>{YEAR})\b"
    rf"|\b(?:(?P<period>thang|quy|qui)\s*|(?P<short_period>t(?=\d)|q(?=[\di])))"
    rf"(?:{PERIOD_NUMBER}\s*(?:,|-|va|den|toi)\s*)*(?P<number>{PERIOD_NUMBER})"
    rf"(?:(?:\s*[/.-]\s*|\s+(?:nam\s+)?)(?P<period_year>{YEAR})\b|{SHORT_YEAR})"
    rf"|(?<![\d/.])(?P<bare_month>\d{{1,2}})[/-](?P<bare_year>{YEAR})(?![\d/])"
    rf"|(?<![\w/.,])(?<!\d-)(?:{YEAR}\s*[/-]\s*)?(?P<year>{YEAR})(?![\d/])")
# "trước ngày 1/7/2025", "trước năm 2025": luật áp dụng là luật ngay trước mốc đó
BEFORE_POINT = re.compile(r"\btruoc\s+(?:(?:ngay|thang|quy|nam|ky)\s+)?$")
# Số lượng có bốn chữ số giống năm (đã bỏ dấu): "2000 trieu", "2000k", "2000 m2". "k", "d", "%" phải viết liền số:
# "2025 k nop" là "không nộp"; "2025 ty le", "2025 ha noi", "2025 dong thoi" không phải số lượng.
QUANTITY_LIKE_YEAR = re.compile(
    r"(?<!nam )(?<![\w.,/-])\d{4}(?:[kd%]|\s*(?:dong(?! thoi)|nghin|ngan|trieu|ty(?! le| gia| trong)|tr|m2|m3|ha(?! (?:noi|giang|tinh|nam|long))|kg"
    r"|tan(?! (?:dung|thu|noi|goc))|lit|usd))(?![a-z0-9])")
QUARTERS = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
LONG_DATE = re.compile(r"ngày (\d{1,2}) tháng (\d{1,2})(?!\d)(?: năm (\d{4}))?")
SHORT_DATE = re.compile(r"(?<![\d/])(\d{1,2})[/-](\d{1,2})(?:[/-](\d{4}))?(?![\d/])")  # "2-11", "31/10", "02/11/2026"
# Ngày ghi đủ năm trong kết luận, kèm thứ nếu có: "31/10/2026 là thứ Bảy", "ngày 31 tháng 10 năm 2026 (Chủ nhật)"
DATED = re.compile(
    r"(?:(?<![\d/])(?P<day>\d{1,2})/(?P<month>\d{1,2})/(?P<year>\d{4})"
    r"|ngày (?P<day2>\d{1,2}) tháng (?P<month2>\d{1,2}) năm (?P<year2>\d{4}))"
    r"(?:\s*(?:là|,|\()?\s*(?P<weekday>thứ (?:Hai|Ba|Tư|Năm|Sáu|Bảy)|Chủ nhật))?", re.IGNORECASE)

# --- Kỳ khai thuế trong câu hỏi (đã bỏ dấu) và hạn theo kỳ trong văn bản luật ---
# Một kỳ có tên loại ("quy 4/2026", "q4/25", "thang 12"), rồi các số nối tiếp ("quy 3, 4", "thang 1 den 3/2027"). Số đứng
# trước đơn vị ("luong thang 10 trieu", "moi quy 1 lan") không phải kỳ.
PERIOD_YEAR = (rf"(?![\w%]|[.,]\d|\s*(?:%|(?:trieu|ty|tr|nghin|ngan|dong|lan|nguoi|buoi)\b))"
               rf"(?:(?:\s*[/.-]\s*|\s+(?:cua\s+)?(?:nam\s+)?)(?P<year>{YEAR})\b|{SHORT_YEAR})?")
TAX_PERIOD = re.compile(
    rf"\b(?:(?P<kind>thang|quy|qui)\s*|(?P<short_kind>t(?=\d)|q(?=[\di])))(?P<number>{PERIOD_NUMBER}){PERIOD_YEAR}")
NEXT_PERIOD_NUMBER = re.compile(
    rf"\s*(?P<link>[,&+-]|va|hoac|hay|den|toi)\s*(?P<number>{PERIOD_NUMBER}){PERIOD_YEAR}"
    r"(?=\s*(?:$|[,;.?!):&+-]|(?:va|hoac|hay|den|toi|nam|cua|thi|la|han|nop|khi|co|bi|phai|chua|cham)\b))")
# "ky 12/2026", "to khai gtgt 12/2026": tháng không ghi chữ "tháng"
UNNAMED_MONTH = re.compile(rf"\b(?:ky|khai|gtgt|tncn|thue)\s+(?P<number>\d{{1,2}})/(?P<year>{YEAR})(?![\d/])")
# "T2" … "T7" không ghi năm là thứ trong tuần, trừ khi đứng ngay sau chữ về tờ khai ("to khai t3")
WEEKDAY_LIKE = re.compile(r"t[2-7]")
AFTER_FILING_WORD = re.compile(r"\b(?:khai|ky|gtgt|tncn|thue)\s*$")
# Danh sách viết liền "quy 1,2,3,4", "quy 3,4", "thang 11,12/2026": dấu phẩy ngăn các kỳ, không phải số lẻ ("thang 1,5 trieu")
JOINED_PERIODS = re.compile(rf"\b(?:(?:thang|quy|qui)\s*\d{{1,2}}(?:,\d{{1,2}}){{2,}}|(?:quy|qui)\s*[1-4],[1-4]"
                            rf"|thang\s*\d{{1,2}},\d{{1,2}}(?=\s*/\s*{YEAR}|\s+nam\s+{YEAR}))"
                            r"(?![\w%]|[.,]\d|\s*(?:%|(?:trieu|ty|tr|nghin|ngan|dong)\b))")
ALL_QUARTERS = re.compile(rf"\b(?:ca\s+)?(?:4|bon|cac|tung|moi)\s+(?:quy|qui)\b(?=\s+(?:(?:cua|trong)\s+)?(?:nam\s+)?{YEAR}\b)")
PERIOD_LINK = re.compile(r"\s*(?:(?P<range>-|den(?: het)?|toi)|[,&+]|va|hoac|hay)\s*")
# "trong thang 1/2027 co han nao": tháng phải nộp, không phải kỳ khai — trừ khi nói về lúc phát sinh
DURING = re.compile(r"\btrong\s*$")
ARISING = re.compile(r"\bphat sinh\b|\bco (?:doanh thu|thu nhap)\b")
MAX_PERIODS = 12  # "tháng 1 đến tháng 12"
# "quy 4 nam ngoai", "quyet toan nam nay": năm tính theo hôm nay. "nam truoc", "nam sau" chỉ hiểu khi đi liền một kỳ
RELATIVE_YEARS = {"nay": 0, "ngoai": -1, "roi": -1, "truoc": -1, "sau": 1, "toi": 1}
PERIOD_RELATIVE_YEAR = re.compile(
    rf"\b((?:thang|quy|qui)\s*{PERIOD_NUMBER}|t\d{{1,2}}|q(?:\d|iv|i{{1,3}}))\s+(?:cua\s+)?nam (nay|ngoai|roi|truoc|sau|toi)\b")
RELATIVE_YEAR = re.compile(r"\bnam (nay|ngoai|roi)\b")
# "nam 2026" là kỳ khai chỉ khi câu hỏi nói về hồ sơ năm; "hạn nộp tờ khai thuế GTGT năm 2026" thì năm chỉ là mốc
YEARLY_FILING = re.compile(r"\bquyet toan\b|\bkhai (?:thue )?(?:theo )?nam\b|\bca nam\b|\bdoanh thu (?:ca )?nam\b"
                           r"|\bky (?:tinh thue |ke toan )?nam\b|\bthong bao doanh thu\b")
NEXT = r"(?:liền kề\s+)?(?:tiếp theo|kế tiếp|sau)"
YEAR_END = r"kể từ ngày kết thúc (?:năm dương lịch|năm tài chính|năm|kỳ quyết toán thuế|kỳ kế toán(?: năm)?)"
PERIOD_DEADLINE = re.compile(
    rf"ngày (?:thứ )?(?P<day>\d{{1,2}}|mười|cuối cùng|cuối)(?: của| trong)? tháng "
    rf"(?:(?P<quarter>đầu(?: tiên)?(?: của)? quý {NEXT}|{NEXT} (?:của )?quý)"
    rf"|(?P<month>{NEXT})"
    rf"|đầu(?: tiên)? (?P<first_month>(?:của )?năm (?:dương lịch )?{NEXT}|{YEAR_END})"
    rf"|thứ (?P<nth_month>\d{{1,2}}) {YEAR_END})\b"
    rf"|ngày (?P<fixed_day>\d{{1,2}}) tháng (?P<fixed_month>\d{{1,2}})(?: của)? năm (?:dương lịch )?{NEXT}\b", re.IGNORECASE)

# --- Văn bản được gọi tên trong câu hỏi (đã bỏ dấu) ---
# "thong tu 80/2021/tt-btc", "nd123/2020", "nghi dinh 123 nam 2020", "luat so 108/2025/qh15", "113/vbhn-vpqh", kèm ngày ban
# hành viết ngay sau. Biểu thức nhận rộng, read_document_mention lọc lại — dùng qua document_mentions.
DOCUMENT_KINDS = {"nd": "nghi dinh", "ttlt": "thong tu lien tich", "tt": "thong tu", "nq": "nghi quyet",
                  "qd": "quyet dinh", "cv": "cong van", "vbhn": "van ban hop nhat"}
ISSUERS = r"(?:btc|cp|bct|btm|ttg|bnv|nhnn|tct|tchq|cst|vpqh|vpcp|(?:ubtv)?qh\d+)"
ISSUER_NAMES = (r"(?:chinh phu|quoc hoi|uy ban thuong vu quoc hoi|bo tai chinh|bo truong bo tai chinh|tong cuc thue|cuc thue"
                r"|thu tuong(?: chinh phu)?)")
DOCUMENT_MENTION = re.compile(
    r"(?:\b(?:(?P<kind>bo luat|luat|phap lenh|nghi quyet|nghi dinh|thong tu lien tich|thong tu|quyet dinh|chi thi|cong van"
    r"|van ban hop nhat)\s+(?:so\s*:?\s*)?|(?P<short_kind>" + "|".join(DOCUMENT_KINDS) + r")\s*(?:so\s+)?)|(?<![\w/.,-]))"
    rf"(?P<digits>\d+(?:\.\d+)?[a-z]?)(?:\s+nam\s+(?P<spoken_year>{YEAR})|(?:\s?/\s?(?P<year>{YEAR}))?"
    rf"(?:\s?/\s?(?P<suffix>[a-z][a-z0-9]*(?:[-/][a-z0-9]+)*(?:\s?-\s?{ISSUERS}\b|\s{ISSUERS}\b)?))?)(?![\w/])"
    rf"(?P<issued>\s*,?\s*(?:(?:cua|do)\s+{ISSUER_NAMES}\s*,?\s*)?(?:ban hanh\s+|ky\s+)?ngay\s+(?P<issue_day>\d{{1,2}})"
    rf"(?:[/.-]|\s+thang\s+)(?P<issue_month>\d{{1,2}})(?:[/.-]|\s+nam\s+)(?P<issue_year>{YEAR})(?!\d))?")
# Đuôi số hiệu của văn bản, để phân biệt với mẫu biểu "05/QTT-TNCN", hợp đồng "01/2024/HDKT". Số hiệu không ghi năm thì
# phải có nơi ban hành.
ISSUER_SUFFIX = re.compile(rf"(?:\b|(?<=nd)|(?<=nq)|(?<=tt)|(?<=qd)|(?<=vbhn)){ISSUERS}\b")
LEGAL_SUFFIX = re.compile(rf"\b(?:{'|'.join(DOCUMENT_KINDS)})\b|{ISSUER_SUFFIX.pattern}")
# Số không ghi loại, không ghi đuôi ("126/2020") chỉ là văn bản khi nối tiếp một văn bản khác, hoặc sau "theo", "văn bản"
LIST_SEPARATOR = re.compile(r"\s*(?:[,;&]|va|hoac|hay|voi)\s*(?:so\s+)?")
DOCUMENT_CUE = re.compile(r"\b(?:theo|can cu|van ban)\s+(?:so\s+)?$")
ARTICLE_MENTION = re.compile(r"\bdieu\s+(\d+[a-z]?)\b")

# --- Tên sắc thuế, khoản thu (đã bỏ dấu) ---
TAX_NAME = re.compile(
    r"\b(?:thue )?(?:gia tri gia tang|thu nhap doanh nghiep|thu nhap ca nhan|tieu thu dac biet|bao ve moi truong"
    r"|gtgt|tndn|tncn|ttdb|bvmt)\b|\bthue (?:tai nguyen|xuat khau|nhap khau|su dung dat(?: phi)?(?: nong nghiep)?)\b"
    r"|\b(?:le phi|thue) (?:mon bai|truoc ba)\b")

# --- Chữ lạ ---
# Chữ ngoài bảng chữ Latin (có dấu tiếng Việt), số, dấu câu thường gặp: model nhỏ đôi khi sinh một ký tự chữ Hán,
# Kirin… lạc vào câu ("thu nhập宅") — không phải chữ của câu trả lời
FOREIGN_SCRIPT = re.compile(r"[Ͱ-ϿЀ-ӿ֐-ۿ฀-๿ᄀ-ᇿ぀-ヿ"
                            r"㐀-䶿一-鿿가-힯豈-﫿]+")

# --- Con số ---
NUMBER_PATTERN = re.compile(r"\d+(?:[.,]\d+)*\s*%?")
# Khoảng "từ 61 ngày đến 90 ngày", "từ trên 20 triệu đồng đến 50 triệu đồng" (đã bỏ dấu)
NUMBER_RANGE = re.compile(r"tu\s+(?:tren\s+)?(\d[\d.]*)\D{0,20}?\s+(?:den|toi)\s+(?:duoi\s+)?(\d[\d.]*)")

# --- Dẫn chiếu và nhãn khoản ---
# Số của chỗ dẫn, không phải dữ kiện: "khoản 1 Điều 9", "điểm a", "19/VBHN-BTC", "252/2026/NĐ-CP", "1. " đầu dòng.
# Số hiệu phải có chữ in hoa sau dấu "/" — ngày "1/7/2026" vẫn phải có căn cứ.
# Số thứ tự ý model tự đánh giữa đoạn ("… thuế [3]. 4. Ngày …") cũng là số đầu dòng, không phải dữ kiện.
REFERENCE_NUMBERS = re.compile(
    r"\b(?:[Đđ]iều|[Kk]hoản|[Đđ]iểm|[Cc]hương|[Mm]ục|[Pp]hụ lục)\s+[0-9IVXL]+[a-zđ]?\b"
    r"|\b\d+(?:/\d{4})?/[0-9]*[A-ZĐ][A-ZĐa-zđ0-9-]*|^\s*\d+\.\s|(?<=[.!?:;] )\d{1,2}\.(?=\s|$)", re.MULTILINE)
# Dẫn chiếu trong chữ luật: "Điều 9", "khoản 2 Điều 9", "khoản 2 của Điều 9"; bỏ "Điều 9.1", "Điều 9/2020"
REFERENCE = re.compile(r"(?:\bkhoản\s+(\d+)\s+(?:của\s+)?)?\bĐiều\s+(\d+[a-zđ]?)\b(?![./]\d)")
# Chỗ tuyên bố trong document_relations.source_label: 'khoản 7 Điều 10', 'Điều 52'
SOURCE_LABEL = re.compile(r"(?:khoản (?P<khoan>\S+) )?Điều (?P<dieu>\S+)")
# Nhãn khoản / điểm ở đầu chữ: "1. ", "2a. ", "a) ", "đ) ".
CLAUSE_LABEL = re.compile(r"^(?:\d+[a-zđ]?\.|[a-zđ]\))\s+")
# Nhãn Điều ở đầu chữ của phần đầu Điều: "Điều 13. ", "Điều 5a. "
ARTICLE_HEADING = re.compile(r"^Điều\s+\d+[a-zđ]?\.?\s+")
# Nhãn đầu khoản / điểm rộng hơn, kể cả "1.2.", "a/", "a.": bỏ khi lấy chữ định nghĩa
NUMBER_PREFIX = re.compile(r"^\s*(?:\d+(?:\.\d+)*[.)]|[a-zđ][)/.])\s*")


# --- Dòng nguồn model chép vào đầu câu trả lời (check_answer.strip_copied_source, guardrail b6) ---
DOCUMENT_TYPES = (r"(?:Văn bản hợp nhất|Bộ luật|Luật|Nghị định|Nghị quyết|Thông tư liên tịch|Thông tư|Quyết định"
                  r"|Công văn|Pháp lệnh)")
DOCUMENT_NUMBER = r"\d+(?:/\d{4})?/[0-9]*[A-ZĐ][A-ZĐa-zđ0-9-]*"  # cùng dạng số hiệu với REFERENCE_NUMBERS
# Mỗi mẫu là một mẩu chép thừa có thể đứng đầu câu; bỏ lần lượt tới khi đầu câu không còn mẩu nào
COPIED_SOURCE_PIECES = [
    re.compile(rf"{DOCUMENT_TYPES}\s+(?:số\s+)?{DOCUMENT_NUMBER}"),            # "Nghị định 252/2026/NĐ-CP"
    re.compile(rf"{DOCUMENT_TYPES}(?=\s*[—–:\[])"),                              # "Nghị định [3]:"
    re.compile(r"\[\d+(?:\s*,\s*\d+)*\]"),                                       # dấu căn cứ đứng đầu
    re.compile(r"(?:[Đđ]iều|[Kk]hoản|[Đđ]iểm|[Mm]ục)\s+\d+[a-zđ]?(?=[\s.,:;—–\[]|$)"),  # "Điều 13", "khoản 3"
    re.compile(r"(?:\d+[a-zđ]?\.|[a-zđ]\))(?=\s)"),                              # nhãn khoản / điểm "3.", "a)"
    re.compile(r"(?:[—–:;,.…]|-(?=\s))+"),                                       # dấu nối, dấu câu thừa
]
# "Theo / Căn cứ … ," — chỉ bỏ khi phần trước dấu phẩy là chỗ dẫn (có loại văn bản, Điều, khoản, dấu [n])
SOURCE_OPENING = re.compile(r"(?:Theo|Căn cứ(?:\s+vào)?)\s+[^,:;]{0,150}?[,:;]\s*")
REFERENCE_WORDS = re.compile(rf"{DOCUMENT_TYPES}|[Đđ]iều\s+\d|[Kk]hoản\s+\d|[Đđ]iểm\s+[a-zđ\d]|quy định|\[\d")

# Số chú thích của văn bản hợp nhất dính vào chữ: "b)[85]", "01 tỷ đồng[3]" — bỏ trong chữ đưa model (chữ sạch)
FOOTNOTE_MARK = re.compile(r"\[\d{1,3}\]")

# --- Giá trị: con số có đơn vị, khoảng ---
# Đơn vị (đã bỏ dấu) → (đơn vị chuẩn, hệ số). Tiền quy về đồng; thời gian giữ nguyên đơn vị — "2 tháng" không tự
# đổi thành 60 ngày (luật tính theo ngày hay tháng là khác nhau).
UNITS = {"ngay": ("ngay", 1), "thang": ("thang", 1), "nam": ("nam", 1), "dong": ("dong", 1), "d": ("dong", 1),
         "nghin": ("dong", 1_000), "ngan": ("dong", 1_000), "k": ("dong", 1_000), "trieu": ("dong", 1_000_000),
         "tr": ("dong", 1_000_000), "ty": ("dong", 1_000_000_000), "%": ("phan_tram", 1)}
NUMBER = r"\d+(?:[.,]\d+)*"
UNIT_WORD = r"(?:ngay|thang|nam|dong|nghin|ngan|trieu|ty|tr|k|d|%)"
# "75 ngày", "500tr", "1,5 tỷ", "15.000.000 đồng", "0,03%" — đơn vị bắt buộc (con số trần không biết là gì)
# Số + đơn vị mà ngay sau là một số khác là ngày tháng ("ngày 31 tháng 10", "tháng 7 năm 2026"), không phải thời lượng.
NOT_A_DATE = r"(?![a-z])(?!\s*\d)"
QUANTITY = re.compile(rf"(?<![\w.,])({NUMBER})\s*({UNIT_WORD}){NOT_A_DATE}")
# Khoảng trong chữ luật (đã bỏ dấu). Đơn vị của đầu dưới có thể bỏ ("từ 5 đến 8 triệu đồng").
RANGE_BETWEEN = re.compile(
    rf"\btu\s+(tren\s+)?({NUMBER})\s*({UNIT_WORD})?(?:[^\d]{{0,25}}?)\s+(?:den|toi)\s+(duoi\s+)?({NUMBER})\s*({UNIT_WORD}){NOT_A_DATE}")
RANGE_ONE_SIDE = re.compile(
    rf"\b(tren|qua|duoi|khong qua|toi da|it nhat|toi thieu|chua den)\s+({NUMBER})\s*({UNIT_WORD}){NOT_A_DATE}"
    rf"|\btu\s+({NUMBER})\s*({UNIT_WORD})(?:\s+dong)?\s+tro\s+(len|xuong)\b")


@dataclass(frozen=True)
class DocumentMention:
    """Chỗ gọi tên văn bản bằng số hiệu; start, end là vị trí trong chữ đã bỏ dấu, gồm cả ngày ban hành viết kèm."""
    kind: str | None  # "nghi dinh"; None: không ghi loại
    number: str  # "80/2021/tt-btc", "123/2020" — đã bỏ dấu, chữ thường
    issued: date | None  # ngày ban hành viết ngay sau số hiệu
    start: int
    end: int


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str  # 'ngay' | 'thang' | 'nam' | 'dong' | 'phan_tram'


@dataclass(frozen=True)
class Range:
    low: float | None  # None = không có đầu dưới
    high: float | None
    unit: str
    low_open: bool = False  # True: không gồm đầu dưới ("từ trên 20 triệu")
    high_open: bool = False

    def contains(self, quantity: Quantity) -> bool:
        if quantity.unit != self.unit:
            return False
        value = quantity.value
        if self.low is not None and (value < self.low or (self.low_open and value == self.low)):
            return False
        if self.high is not None and (value > self.high or (self.high_open and value == self.high)):
            return False
        return True

    def describe(self) -> str:
        """'từ 61 đến 90 ngày' — viết lại để hiện trong dữ kiện code tính."""
        unit = {"ngay": "ngày", "thang": "tháng", "nam": "năm", "dong": "đồng", "phan_tram": "%"}[self.unit]
        low, high = (readable_number(v, self.unit) if v is not None else None for v in (self.low, self.high))
        if low and high:
            return f"từ {'trên ' if self.low_open else ''}{low} đến {'dưới ' if self.high_open else ''}{high} {unit}"
        if low:
            return f"{'trên' if self.low_open else 'từ'} {low} {unit}{'' if self.low_open else ' trở lên'}"
        return f"{'dưới' if self.high_open else 'không quá'} {high} {unit}"


def parse_number(text: str) -> float | None:
    """'15.000.000' → 15000000; '1,5' → 1.5; '1.5' → 1.5; '0,03' → 0.03. ',' là thập phân; '.' theo sau đúng 3 chữ
    số là phân cách nghìn. Không phân định được ('1.5.3') → None."""
    if "," in text:
        whole, _, fraction = text.rpartition(",")
        if not re.fullmatch(r"\d{1,3}(?:\.\d{3})*|\d+", whole) or not fraction.isdigit():
            return None
        return float(whole.replace(".", "") + "." + fraction)
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", text):
        return float(text.replace(".", ""))
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text)
    return None


def readable_number(value: float, unit: str) -> str:
    """15000000 đồng → '15 triệu'; 1.5e9 → '1,5 tỷ'; 75 → '75'."""
    for size, word in ((1_000_000_000, "tỷ"), (1_000_000, "triệu")):
        if unit == "dong" and value >= size:
            return f"{value / size:g} {word}".replace(".", ",")
    return f"{value:g}".replace(".", ",")


def to_quantity(number: str, unit_word: str) -> Quantity | None:
    value = parse_number(number)
    if value is None:
        return None
    unit, factor = UNITS[unit_word]
    return Quantity(value * factor, unit)


def find_quantities(text: str) -> list[Quantity]:
    """Mọi con số có đơn vị trong chữ (câu hỏi hoặc câu trả lời)."""
    found = (to_quantity(number, unit) for number, unit in QUANTITY.findall(remove_diacritics(text)))
    return [quantity for quantity in found if quantity is not None]


def find_ranges(text: str) -> list[Range]:
    """Các khoảng trong chữ luật: 'từ A đến B', 'từ trên A đến dưới B', 'trên A', 'quá A', 'dưới A', 'không quá A',
    'tối đa A', 'ít nhất A', 'từ A trở lên / trở xuống'. Đầu dưới không ghi đơn vị thì lấy đơn vị của đầu trên."""
    plain = remove_diacritics(text)
    ranges = []
    covered = []
    for match in RANGE_BETWEEN.finditer(plain):
        above, low_number, low_unit, below, high_number, high_unit = match.groups()
        high = to_quantity(high_number, high_unit)
        low = to_quantity(low_number, low_unit or high_unit)
        if low and high and low.unit == high.unit:
            ranges.append(Range(low.value, high.value, high.unit, low_open=bool(above), high_open=bool(below)))
            covered.append(match.span())
    for match in RANGE_ONE_SIDE.finditer(plain):
        if any(start <= match.start() < end for start, end in covered):  # "trên" của "từ trên A đến B" đã đọc
            continue
        word, number, unit_word, from_number, from_unit, direction = match.groups()
        quantity = to_quantity(number or from_number, unit_word or from_unit)
        if quantity is None:
            continue
        if direction:
            ranges.append(Range(quantity.value, None, quantity.unit) if direction == "len"
                          else Range(None, quantity.value, quantity.unit))
        elif word in ("tren", "qua"):
            ranges.append(Range(quantity.value, None, quantity.unit, low_open=True))
        elif word in ("duoi", "chua den"):
            ranges.append(Range(None, quantity.value, quantity.unit, high_open=True))
        elif word in ("khong qua", "toi da"):
            ranges.append(Range(None, quantity.value, quantity.unit))
        else:  # ít nhất, tối thiểu
            ranges.append(Range(quantity.value, None, quantity.unit))
    return ranges


def remove_diacritics(text: str) -> str:
    """Bỏ dấu tiếng Việt để khớp từ khoá ('Hóa đơn' → 'hoa don'). 'đ' không phải dấu kết hợp nên đổi riêng."""
    decomposed = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def read_document_mention(match: re.Match, previous_end: int | None) -> DocumentMention | None:
    """Lọc một chỗ khớp DOCUMENT_MENTION; `previous_end`: cuối văn bản được gọi tên ngay trước nó. Không phải số hiệu văn
    bản (tháng "7/2025", mẫu biểu "05/QTT-TNCN", niên độ "2024/2025") → None."""
    kind = match["kind"] or DOCUMENT_KINDS.get(match["short_kind"])
    digits, suffix, year, end = match["digits"], match["suffix"], match["year"] or match["spoken_year"], match.end()
    issued = None
    if "." in digits and not (match["year"] and suffix):  # "66.23/2026/nq-cp"; "1.5/2025" không phải số hiệu
        return None
    if match["issued"]:
        try:
            issued = date(int(match["issue_year"]), int(match["issue_month"]), int(match["issue_day"]))
        except ValueError:
            pass
        if issued is None or (year and int(year) != issued.year):  # ngày khác năm số hiệu là mốc của câu hỏi
            issued, end = None, match.start("issued")
    if suffix:
        suffix = re.sub(r"\s?-\s?|\s", "-", suffix)
        if not (LEGAL_SUFFIX if year else ISSUER_SUFFIX).search(suffix) and not (kind and (year or "-" in suffix)):
            return None
    else:
        year = year or (kind and issued and str(issued.year))
        if not year or re.fullmatch(YEAR, digits):
            return None
        if kind is None:
            if match["spoken_year"] or re.fullmatch(r"0?[1-9]|1[0-2]", digits):  # "7/2025" trần là tháng
                return None
            before = match.string[:match.start()]
            is_continued = previous_end is not None and LIST_SEPARATOR.fullmatch(before, previous_end)
            if not is_continued and not DOCUMENT_CUE.search(before):
                return None
    return DocumentMention(kind, "/".join(part for part in (digits, year, suffix) if part), issued, match.start(), end)


def document_mentions(text: str) -> list[DocumentMention]:
    """Các văn bản được gọi tên bằng số hiệu, theo thứ tự viết."""
    found: list[DocumentMention] = []
    for match in DOCUMENT_MENTION.finditer(remove_diacritics(text)):
        if mention := read_document_mention(match, found[-1].end if found else None):
            found.append(mention)
    return found


def without_document_mentions(text: str) -> str:
    """Chữ bỏ các chỗ gọi tên văn bản — để tìm theo nội dung. Không có chỗ nào thì trả nguyên chữ."""
    mentions = document_mentions(text)
    if not mentions:
        return text
    composed = unicodedata.normalize("NFC", text)
    if len(composed) != len(remove_diacritics(text)):  # ký tự lạ làm lệch vị trí → cắt trên chữ đã bỏ dấu
        composed = remove_diacritics(text)
    pieces, last = [], 0
    for mention in mentions:
        pieces.append(composed[last:mention.start])
        last = mention.end
    return " ".join(" ".join(pieces + [composed[last:]]).split())


def without_time(text: str) -> str:
    """Chữ bỏ các cụm chỉ thời gian ("năm 2026", "quý 4", "hiện nay"): mốc đã lọc ở SQL theo hiệu lực, để lại trong câu tìm
    thì kéo về các văn bản chỉ áp dụng cho một năm. Bỏ hết thì trả nguyên chữ."""
    composed, plain = unicodedata.normalize("NFC", text), remove_diacritics(text)
    if len(composed) != len(plain):  # ký tự lạ làm lệch vị trí
        composed = plain
    pieces, last = [], 0
    for match in TIME_EXPRESSION.finditer(plain):
        pieces.append(composed[last:match.start()])
        last = match.end()
    return " ".join(" ".join(pieces + [composed[last:]]).split()) or text


def time_points(text: str, today: date | None = None) -> list[re.Match]:
    """Các mốc có ghi năm trong chữ, theo thứ tự viết; bỏ số hiệu văn bản và số lượng giống năm. "quý 4 năm ngoái" là mốc
    có năm, tính theo `today`."""
    plain = QUANTITY_LIKE_YEAR.sub(" ", remove_diacritics(without_document_mentions(text)))
    return list(TIME_POINT.finditer(with_written_years(plain, today or date.today())))


def last_day_of_month(year: int, month: int) -> date:
    return date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)


def read_time_point(match: re.Match, today: date) -> tuple[date, str] | None:
    """(ngày, nguồn) của một mốc; không có ngày / tháng / quý đó ("31/2/2026", "quý 5") → None.

    Kỳ (tháng, quý, nửa năm, năm) → ngày cuối kỳ; kỳ đang chứa hôm nay → hôm nay: ngày cuối kỳ có thể đã sau ngày hết
    hiệu lực của văn bản đang áp dụng (docs/thanh-phan/luong-tra-loi.md). "Trước …" → ngày liền trước mốc."""
    source = "ky_trong_cau_hoi"
    if match["day_year"]:
        try:
            first = last = date(int(match["day_year"]), int(match["month"]), int(match["day"]))
        except ValueError:
            return None
        source = "ngay_trong_cau_hoi"
    elif match["year"]:
        first, last, source = date(int(match["year"]), 1, 1), date(int(match["year"]), 12, 31), "nam_trong_cau_hoi"
    elif match["half_year"]:
        first, last = date(int(match["half_year"]), 1, 1), date(int(match["half_year"]), 6, 30)
    else:
        year = int(match["period_year"] or match["bare_year"] or f"20{match['short_year']}")
        number = match["number"] or match["bare_month"]
        number = QUARTERS.get(number) or int(number)
        months = 3 if match["period"] in ("quy", "qui") or match["short_period"] == "q" else 1
        if not 1 <= number <= 12 // months:
            return None
        first, last = date(year, (number - 1) * months + 1, 1), last_day_of_month(year, number * months)
    if BEFORE_POINT.search(match.string[:match.start()]):
        return first - timedelta(days=1), source
    if first < last and first <= today <= last:
        return today, "nam_hien_tai" if match["year"] else source
    return last, source


def find_as_of_date(question: str, today: date) -> tuple[date | None, str]:
    """Mốc thời gian theo quy tắc. Trả (ngày, nguồn); không đọc được → (None, ''). Có nhiều mốc → lấy mốc sau cùng."""
    for match in reversed(time_points(question, today)):
        if (point := read_time_point(match, today)) is not None:
            return point
    if re.search(r"hien nay|hien hanh|bay gio|hien tai", remove_diacritics(question)):
        return today, "hien_hanh"
    return None, ""


@dataclass(frozen=True)
class TaxPeriod:
    kind: str  # "tháng", "quý", "năm"
    number: int  # tháng 1–12, quý 1–4; kỳ năm: 1
    year: int

    @property
    def last_month(self) -> int:
        return {"tháng": self.number, "quý": self.number * 3, "năm": 12}[self.kind]

    @property
    def name(self) -> str:
        return f"năm {self.year}" if self.kind == "năm" else f"{self.kind} {self.number}/{self.year}"


def with_written_years(plain: str, today: date) -> str:
    """"quy 4 nam ngoai" → "quy 4 nam 2025". Chữ đã bỏ dấu."""
    return PERIOD_RELATIVE_YEAR.sub(lambda m: f"{m[1]} nam {today.year + RELATIVE_YEARS[m[2]]}", plain)


@dataclass
class WrittenPeriod:
    """Một kỳ đúng như viết trong câu; year None: không ghi năm."""
    kind: str
    number: int
    year: int | None
    start: int
    end: int


def written_periods(plain: str) -> list[WrittenPeriod]:
    """Các kỳ tháng, quý viết trong câu (đã bỏ dấu), theo thứ tự."""
    def read(match: re.Match, kind: str) -> WrittenPeriod:
        groups = match.groupdict()
        year = groups["year"] or (f"20{groups['short_year']}" if groups.get("short_year") else None)
        number = QUARTERS.get(match["number"]) or int(match["number"])
        return WrittenPeriod(kind, number, int(year) if year else None, match.start(), match.end())

    found = []
    for head in TAX_PERIOD.finditer(plain):
        before = plain[:head.start()]
        if found and head.start() < found[-1].end:
            continue
        if re.search(r"\d\s*$", before) or (DURING.search(before) and not ARISING.search(plain)):
            continue  # "20 tháng 1" là ngày
        written = read(head, "quý" if (head["kind"] or head["short_kind"]).startswith("q") else "tháng")
        if WEEKDAY_LIKE.fullmatch(head[0]) and not AFTER_FILING_WORD.search(before):
            continue
        found.append(written)
        while following := NEXT_PERIOD_NUMBER.match(plain, found[-1].end):
            found.append(read(following, written.kind))
            found[-1].start = following.start("number")
    for match in UNNAMED_MONTH.finditer(plain):
        if not any(period.start <= match.start("number") < period.end for period in found):
            found.append(read(match, "tháng"))
    return sorted((p for p in found if 1 <= p.number <= (4 if p.kind == "quý" else 12)), key=lambda p: p.start)


def tax_periods(question: str, as_of: date, today: date | None = None) -> list[TaxPeriod]:
    """Kỳ khai thuế nêu trong câu hỏi, tối đa MAX_PERIODS. Kỳ không ghi năm lấy năm theo thứ tự: năm của kỳ đứng sau nối với
    nó ("quý 3 và quý 4/2025"); lần kế tiếp sau kỳ đứng trước nối với nó ("tháng 12/2026 và tháng 1"); năm viết riêng
    trong câu ("quý 4 của năm 2025"); kỳ kết thúc gần mốc nhất. Ngày đủ năm ("nộp ngày 2/2/2027") là ngày nộp, không
    cho biết năm của kỳ."""
    today = today or date.today()
    plain = QUANTITY_LIKE_YEAR.sub(" ", remove_diacritics(without_document_mentions(question)))
    plain = with_written_years(plain, today)
    plain = JOINED_PERIODS.sub(lambda m: m[0].replace(",", ", "), ALL_QUARTERS.sub("quy 1 den quy 4", plain))
    written = written_periods(plain)
    years = [(match.start(), int(match["year"])) for match in TIME_POINT.finditer(plain) if match["year"]
             and not any(period.start <= match.start() < period.end for period in written)]
    links = [PERIOD_LINK.fullmatch(plain, before.end, after.start) for before, after in zip(written, written[1:])]

    def position(period: TaxPeriod) -> int:
        return period.year * 12 + period.last_month

    def nearest(item: WrittenPeriod, target: date) -> TaxPeriod:
        options = [TaxPeriod(item.kind, item.number, target.year + offset) for offset in (-1, 0, 1)]
        return min(options, key=lambda p: abs(last_day_of_month(p.year, p.last_month) - target))

    resolved: list[TaxPeriod | None] = [TaxPeriod(p.kind, p.number, p.year) if p.year else None for p in written]
    for i in reversed(range(len(written) - 1)):
        if resolved[i] is None and links[i] and resolved[i + 1]:
            period = TaxPeriod(written[i].kind, written[i].number, resolved[i + 1].year)
            # kể theo thứ tự thời gian: "quý 4 và quý 1/2027" là quý 4/2026
            first_month = position(period) - (2 if period.kind == "quý" else 0)
            resolved[i] = (TaxPeriod(period.kind, period.number, period.year - 1)
                           if first_month > position(resolved[i + 1]) else period)
    for i, item in enumerate(written):
        if resolved[i] is not None:
            continue
        if i and links[i - 1]:
            before = resolved[i - 1]
            period = TaxPeriod(item.kind, item.number, before.year)
            resolved[i] = period if position(period) >= position(before) else TaxPeriod(item.kind, item.number, before.year + 1)
        elif years:
            year = next((year for start, year in years if start >= item.end), years[-1][1])
            resolved[i] = TaxPeriod(item.kind, item.number, year)
        else:
            resolved[i] = nearest(item, as_of)

    found = []
    for i, period in enumerate(resolved):
        if i and links[i - 1] and links[i - 1]["range"] and resolved[i - 1].kind == period.kind:
            step = 3 if period.kind == "quý" else 1
            for month in range(position(resolved[i - 1]) + step, min(position(period), position(resolved[i - 1]) + 12 * step), step):
                year, last_month = (month - 1) // 12, (month - 1) % 12 + 1
                found.append(TaxPeriod(period.kind, last_month // step, year))
        found.append(period)
    if YEARLY_FILING.search(plain):
        whole_years = [year for start, year in years if ARISING.search(plain) or not re.search(r"\btrong nam\s*$", plain[:start])]
        whole_years += [today.year + RELATIVE_YEARS[match[1]] for match in RELATIVE_YEAR.finditer(plain)]
        found += [TaxPeriod("năm", 1, year) for year in whole_years]
    return list(dict.fromkeys(found))[:MAX_PERIODS]


@dataclass(frozen=True)
class PeriodDeadline:
    phrase: str  # cụm chữ của luật
    day: date
    line: str  # cả dòng chứa cụm: cho biết hạn này là hạn của việc gì


def period_deadlines(text: str, period: TaxPeriod) -> list[PeriodDeadline]:
    """Các hạn theo kỳ trong chữ luật, tính cho kỳ này; cụm dành cho loại kỳ khác thì bỏ qua."""
    found = []
    for match in PERIOD_DEADLINE.finditer(text):
        kind = "quý" if match["quarter"] else "tháng" if match["month"] else "năm"
        if kind != period.kind:
            continue
        # số tháng kể từ tháng cuối của kỳ
        months = int(match["nth_month"] or match["fixed_month"] or 1)
        index = period.year * 12 + period.last_month - 1 + months
        year, month = index // 12, index % 12 + 1
        written_day = (match["fixed_day"] or match["day"]).lower()
        try:
            day = (last_day_of_month(year, month) if written_day.startswith("cuối")
                   else date(year, month, 10 if written_day == "mười" else int(written_day)))
        except ValueError:  # "ngày 31 tháng 2"
            continue
        end = text.find("\n", match.end())
        line = text[text.rfind("\n", 0, match.start()) + 1:end if end >= 0 else len(text)]
        found.append(PeriodDeadline(" ".join(match[0].split()), day, line))
    return found


def self_check() -> None:
    assert remove_diacritics("Hóa đơn ĐIỆN TỬ") == "hoa don dien tu"
    assert without_time("Từ năm 2027 mức thuế khoán quý 4 là bao nhiêu") == "Từ mức thuế khoán là bao nhiêu"
    assert without_time("Hạn nộp thuế đất") == "Hạn nộp thuế đất" and without_time("năm 2026") == "năm 2026"
    # kỳ khai thuế
    december = date(2026, 12, 28)
    for text, names in (("Hạn nộp tờ khai thuế GTGT quý 4/2026", ["quý 4/2026"]), ("tờ khai GTGT 12/2026", ["tháng 12/2026"]),
                        ("Tờ khai quý 4 nộp ngày 2/2/2027 có quá hạn không", ["quý 4/2026"]),
                        ("Hạn quý 4 là 31/1/2027 hay 1/2/2027?", ["quý 4/2026"]),
                        ("Tờ khai tháng 12 nộp ngày 21/1/2027 có quá hạn không", ["tháng 12/2026"]),
                        ("tờ khai tháng 12 và quý 4/2026", ["tháng 12/2026", "quý 4/2026"]),
                        ("tờ khai quý 4 và tháng 12/2026", ["quý 4/2026", "tháng 12/2026"]),
                        ("tờ khai quý 3 và tháng 1/2027", ["quý 3/2026", "tháng 1/2027"]), ("quý 4 và quý 1/2027", ["quý 4/2026", "quý 1/2027"]),
                        ("tháng 12/2026 và tháng 1", ["tháng 12/2026", "tháng 1/2027"]),
                        ("tờ khai T12/25", ["tháng 12/2025"]), ("Q3/25", ["quý 3/2025"]), ("quý 4/25", ["quý 4/2025"]),
                        ("quý 4 năm ngoái", ["quý 4/2025"]), ("quý 1 năm nay", ["quý 1/2026"]), ("quý 1 năm sau", ["quý 1/2027"]),
                        ("quyết toán thuế năm ngoái", ["năm 2025"]), ("quyết toán năm 2025 và 2026", ["năm 2025", "năm 2026"]),
                        ("tháng 11/2026 đến tháng 2/2027", ["tháng 11/2026", "tháng 12/2026", "tháng 1/2027", "tháng 2/2027"]),
                        ("tháng 11 đến tháng 1", ["tháng 11/2026", "tháng 12/2026", "tháng 1/2027"]),
                        ("tháng 11 đến tháng 1/2027", ["tháng 11/2026", "tháng 12/2026", "tháng 1/2027"]),
                        ("từ tháng 1 đến tháng 12/2026", [f"tháng {n}/2026" for n in range(1, 13)]),
                        ("các quý 1, 2 và 3/2026", ["quý 1/2026", "quý 2/2026", "quý 3/2026"]),
                        ("tháng 1-3/2026", ["tháng 1/2026", "tháng 2/2026", "tháng 3/2026"]),
                        ("quý 1,2,3,4 năm 2026", [f"quý {n}/2026" for n in range(1, 5)]), ("quý 3,4/2026", ["quý 3/2026", "quý 4/2026"]),
                        ("tháng 11,12/2026", ["tháng 11/2026", "tháng 12/2026"]), ("lương tháng 1,5 triệu", []),
                        ("tờ khai cả 4 quý năm 2026", [f"quý {n}/2026" for n in range(1, 5)]),
                        ("thuế quý 3,4 tỷ", []), ("các quý của năm 2025", [f"quý {n}/2025" for n in range(1, 5)]),
                        ("Lương tháng 10 triệu thì hạn quyết toán", []), ("mỗi tháng 12 triệu", []), ("mỗi quý 1 lần", []),
                        ("Chủ nhật thì nộp T2 được không", []), ("tờ khai T3/2026", ["tháng 3/2026"]), ("tờ khai T3", ["tháng 3/2027"]),
                        ("Trong năm 2027 hạn nộp hồ sơ quyết toán thuế TNDN", []), ("tháng 12, 20 người", ["tháng 12/2026"]),
                        ("Hạn nộp tờ khai thuế GTGT năm 2026", []), ("quý 4/2026 và quý 1", ["quý 4/2026", "quý 1/2027"]),
 ("tờ khai quý IV năm 2026", ["quý 4/2026"]),
                        ("nộp tờ khai quý 4 khi nào", ["quý 4/2026"]), ("tờ khai tháng 1 nộp hạn nào", ["tháng 1/2027"]),
                        ("hạn tờ khai Q3 và q4/2026", ["quý 3/2026", "quý 4/2026"]), ("tờ khai t12/2026", ["tháng 12/2026"]),
                        ("tờ khai quý 3 và quý 4/2025", ["quý 3/2025", "quý 4/2025"]),
                        ("tháng 1 đến tháng 3/2027", ["tháng 1/2027", "tháng 2/2027", "tháng 3/2027"]),
                        ("quyết toán thuế TNDN năm 2026", ["năm 2026"]), ("tờ khai quý 4 của năm 2025", ["quý 4/2025"]),
                        ("tờ khai quý 4/2026 và quyết toán năm 2026", ["quý 4/2026", "năm 2026"]),
                        ("Hạn nộp thuế GTGT năm 2026", []), ("hạn nộp ngày 20 tháng 1", []), ("hạn 20 tháng 1 năm 2027", []),
                        ("trong tháng 1/2027 có hạn nộp nào", []), ("quý 5/2026", []), ("quá hạn 3 tháng", []),
                        ("doanh thu phát sinh trong tháng 12/2026", ["tháng 12/2026"]),
                        ("Thông tư 80/2021/TT-BTC về thời hạn nộp", [])):
        assert [p.name for p in tax_periods(text, december, december)] == names, (text, tax_periods(text, december, december))
    assert [p.name for p in tax_periods("tờ khai quý 4", date(2027, 2, 5))] == ["quý 4/2026"], "kỳ kết thúc gần mốc nhất"
    # hạn theo kỳ trong chữ luật
    month, quarter, year = (TaxPeriod("tháng", 12, 2026), TaxPeriod("quý", 4, 2026), TaxPeriod("năm", 1, 2026))
    for text, period, day in (
            ("chậm nhất là ngày thứ 20 của tháng tiếp theo tháng phát sinh nghĩa vụ thuế", month, date(2027, 1, 20)),
            ("ngày thứ mười của tháng kế tiếp", month, date(2027, 1, 10)), ("ngày 07 của tháng sau tháng phát sinh", month, date(2027, 1, 7)),
            ("ngày thứ 20 của tháng tiếp theo liền kề tháng phát sinh", TaxPeriod("tháng", 1, 2027), date(2027, 2, 20)),
            ("ngày cuối cùng của tháng đầu của quý tiếp theo quý phát sinh nghĩa vụ thuế", quarter, date(2027, 1, 31)),
            ("ngày cuối cùng của tháng đầu quý tiếp theo liền kề quý phát sinh", TaxPeriod("quý", 1, 2027), date(2027, 4, 30)),
            ("ngày 30 của tháng đầu quý sau", quarter, date(2027, 1, 30)),
            ("ngày thứ 30 của tháng đầu tiên quý tiếp theo", TaxPeriod("quý", 3, 2026), date(2026, 10, 30)),
            ("ngày 20 của tháng tiếp theo của quý phát sinh nghĩa vụ thuế", quarter, date(2027, 1, 20)),
            ("ngày cuối cùng của tháng đầu tiên của năm dương lịch tiếp theo hoặc của năm tài chính", year, date(2027, 1, 31)),
            ("ngày cuối cùng của tháng đầu tiên kể từ ngày kết thúc năm dương lịch", year, date(2027, 1, 31)),
            ("ngày cuối cùng của tháng thứ 03 kể từ ngày kết thúc kỳ quyết toán thuế", year, date(2027, 3, 31)),
            ("ngày cuối cùng của tháng thứ 4 kể từ ngày kết thúc năm dương lịch", year, date(2027, 4, 30)),
            ("chậm nhất ngày 31 tháng 3 của năm dương lịch tiếp theo năm tính thuế", year, date(2027, 3, 31))):
        assert [found.day for found in period_deadlines(text, period)] == [day], (text, period_deadlines(text, period))
        assert not any(period_deadlines(text, other) for other in (month, quarter, year) if other.kind != period.kind), text
    for text in ("ngày thứ 10 kể từ ngày tiếp theo ngày phát sinh nghĩa vụ thuế", "ngày cuối cùng của tháng tính đủ 12 tháng",
                 "ngày cuối cùng của tháng đầu tiên của năm dương lịch hoặc năm tài chính đối với hồ sơ khai thuế năm",
                 "ngày cuối cùng của tháng thứ 04 kể từ ngày cuối cùng của tháng tính đủ 12 tháng liên tục",
                 "ngày cuối cùng của tháng liền trước tháng đề nghị", "ngày 31 tháng 10", "ngày 31 tháng 7 của năm tính thuế"):
        assert not any(period_deadlines(text, period) for period in (month, quarter, year)), text
    today = date(2026, 10, 23)
    assert find_as_of_date("năm 2026 có được gia hạn nộp thuế GTGT", today) == (today, "nam_hien_tai")
    assert find_as_of_date("thuế suất năm 2025", today) == (date(2025, 12, 31), "nam_trong_cau_hoi")
    assert find_as_of_date("hạn nộp ngày 5/3/2025", today) == (date(2025, 3, 5), "ngay_trong_cau_hoi")
    assert find_as_of_date("thuế suất hiện nay", today) == (today, "hien_hanh")
    assert find_as_of_date("thuế suất là bao nhiêu", today) == (None, "")
    assert find_as_of_date("nộp ngày 5 tháng 3 năm 2025", today) == (date(2025, 3, 5), "ngay_trong_cau_hoi")
    for text in ("tờ khai quý I/2025", "quý 1 năm 2025", "tháng 3/2025", "kỳ 3/2025", "Tháng 3 năm 2025", "quý i 2025"):
        assert find_as_of_date(text, today) == (date(2025, 3, 31), "ky_trong_cau_hoi"), text
    assert find_as_of_date("tháng 12/2025", today)[0] == date(2025, 12, 31)
    assert find_as_of_date("tờ khai Q3/25", today)[0] == date(2025, 9, 30) == find_as_of_date("quý 3 năm ngoái", today)[0]
    assert find_as_of_date("quý 1 năm nay", today)[0] == date(2026, 3, 31)
    assert find_as_of_date("tháng 2/2028", today)[0] == date(2028, 2, 29)
    assert find_as_of_date("quý 4/2026", today) == (today, "ky_trong_cau_hoi"), "kỳ đang chứa hôm nay"
    assert find_as_of_date("quý 1/2026", today)[0] == date(2026, 3, 31), "kỳ đã qua trong năm nay: luật lúc đó"
    assert find_as_of_date("mở hộ ngày 5/3/2025 thì năm 2026 nộp gì", today) == (today, "nam_hien_tai"), "mốc sau cùng"
    assert find_as_of_date("doanh thu 2000 triệu năm 2025", today)[0] == date(2025, 12, 31)
    assert find_as_of_date("năm 2025 đồng thời nộp", today)[0] == date(2025, 12, 31), "'đồng' của 'đồng thời'"
    assert find_as_of_date("ngày 31/2/2026", today) == (None, ""), "ngày không có thật không làm hỏng câu hỏi"
    for text in ("Thông tư 80/2021/TT-BTC còn hiệu lực không", "nghị định 123/2020 nói gì", "tt 78/2021", "theo 123/2020",
                 "Luật số 108/2025/QH15", "doanh thu 2000 triệu", "phạt 2000 đồng", "hoá đơn 2000k"):
        assert find_as_of_date(text, today) == (None, ""), text
    for text, day in (
            ("Q3/2025", date(2025, 9, 30)), ("quí 3/2025", date(2025, 9, 30)), ("quý 3, 4/2025", date(2025, 12, 31)),
            ("quý 3 và 4/2025", date(2025, 12, 31)), ("quý 3 và quý 4 năm 2025", date(2025, 12, 31)),
            ("T3/2025", date(2025, 3, 31)), ("tháng 1-3/2025", date(2025, 3, 31)), ("kỳ 12-2025", date(2025, 12, 31)),
            ("15.3.2025", date(2025, 3, 15)), ("từ 01/01/2025-30/06/2025", date(2025, 6, 30)),
            ("niên độ 2024/2025", date(2025, 12, 31)), ("giai đoạn 2024-2025", date(2025, 12, 31)),
            ("6 tháng đầu năm 2025", date(2025, 6, 30)), ("6 tháng cuối năm 2025", date(2025, 12, 31)),
            ("trước ngày 1/7/2025", date(2025, 6, 30)), ("trước tháng 7/2025", date(2025, 6, 30)),
            ("trước năm 2025", date(2024, 12, 31)), ("2025 k nộp có sao không", date(2025, 12, 31)),
            ("2025 tỷ lệ % là bao nhiêu", date(2025, 12, 31)), ("2024 Hà Nội thu lệ phí nào", date(2024, 12, 31)),
            ("Nghị định 125/2020 năm 2024 còn hiệu lực không", date(2024, 12, 31)),
            ("Nghị định 125/2020/NĐ-CP ngày 5/3/2025 có áp dụng không", date(2025, 3, 5))):
        assert find_as_of_date(text, today)[0] == day, (text, find_as_of_date(text, today))
    for text in ("thửa đất 2000 m2", "2000 ha đất trồng lúa", "2000 tấn xi măng", "mẫu 05/QTT-TNCN", "hợp đồng 01/2024/HĐKT", "hợp đồng số 45/2024",
                 "Nghị định 125/2020/NĐ-CP ngày 19/10/2020 của Chính phủ", "Nghị định 123 năm 2020",
                 "NĐ 125/2020 ngày 19 tháng 10 năm 2020", "Luật 38 của Quốc hội ngày 13/6/2019"):
        assert find_as_of_date(text, today) == (None, ""), (text, find_as_of_date(text, today))

    def named(text: str) -> list[tuple[str | None, str]]:
        return [(mention.kind, mention.number) for mention in document_mentions(text)]

    assert named("Thông tư số 80/2021/TT-BTC còn hiệu lực không") == [("thong tu", "80/2021/tt-btc")]
    assert named("NĐ 123/2020, 126/2020 và Luật 108/2025/QH15") == \
        [("nghi dinh", "123/2020"), (None, "126/2020"), ("luat", "108/2025/qh15")]
    assert named("theo 113/VBHN-VPQH") == [(None, "113/vbhn-vpqh")]
    assert named("tờ khai 7/2025, ngày 5/3/2025, 500.000/tháng, giảm 1/13") == [], "tháng, ngày, tỷ lệ không phải số hiệu"
    assert named("mẫu 05/QTT-TNCN, 04/SS-HĐĐT, 01/GTGT; hợp đồng 45/2024; niên độ 2024/2025; 01/2024/HĐKT") == []
    assert named("Nghị định 123 năm 2020") == [("nghi dinh", "123/2020")]
    assert named("nđ123/2020; tt 80/2021/TT BTC; 80/2021/TT- BTC; 126/2020/NĐCP; công văn 1234/CTHN-TTHT") == [
        ("nghi dinh", "123/2020"), ("thong tu", "80/2021/tt-btc"), (None, "80/2021/tt-btc"), (None, "126/2020/ndcp"),
        ("cong van", "1234/cthn-ttht")]
    assert named("Nghị quyết 66.23/2026/NQ-CP; giảm 1.5/2025; 100.000/tháng") == [("nghi quyet", "66.23/2026/nq-cp")]
    assert named("theo 123/2020 thì sao") == [(None, "123/2020")]
    assert named("Luật 38 của Quốc hội ngày 13/6/2019") == [("luat", "38/2019")]
    issued = document_mentions("Nghị định 125/2020/NĐ-CP của Chính phủ ngày 19/10/2020 nói gì")
    assert issued[0].issued == date(2020, 10, 19) and without_document_mentions(
        "Nghị định 125/2020/NĐ-CP của Chính phủ ngày 19/10/2020 nói gì") == "nói gì"
    assert document_mentions("Nghị định 125/2020 ngày 5/3/2025")[0].issued is None, "ngày khác năm: mốc của câu hỏi"
    assert without_document_mentions("Điều 13 Nghị định 125/2020 phạt bao nhiêu") == "Điều 13 phạt bao nhiêu"
    assert without_document_mentions("Thuế suất  là bao nhiêu?") == "Thuế suất  là bao nhiêu?", "không có thì giữ nguyên"
    assert TIME_EXPRESSION.sub(" ", "phat nam 2026 ngay 5/3/2025").split() == ["phat"]
    assert NUMBER_RANGE.findall("tu 61 ngay den 90 ngay") == [("61", "90")]
    assert REFERENCE.findall("theo khoản 2 Điều 9 Luật này; Điều 9.1") == [("2", "9")]
    assert SHORT_DATE.findall("hạn 2-11 và 02/11/2026") == [("2", "11", ""), ("02", "11", "2026")]
    # con số: dấu chấm / phẩy kiểu Việt Nam
    for text, value in (("15.000.000", 15e6), ("1,5", 1.5), ("1.5", 1.5), ("0,03", 0.03), ("500", 500), ("1.234,5", 1234.5)):
        assert parse_number(text) == value, text
    assert parse_number("1.5.3") is None, "không phân định được → không đoán"
    # cặp diễn đạt: nhiều cách viết cùng một giá trị
    million = Quantity(500e6, "dong")
    for text in ("doanh thu 500 triệu", "500tr", "500.000.000 đồng", "0,5 tỷ đồng"):
        assert find_quantities(text) == [million], text
    assert find_quantities("chậm 75 ngày") == [Quantity(75, "ngay")]
    assert find_quantities("Điều 13 khoản 4") == [], "con số không đơn vị không phải dữ kiện"
    assert find_quantities("chậm nhất là ngày 31 tháng 10 năm 2026") == [], "ngày tháng không phải thời lượng"
    assert find_quantities("chậm nhất 30 ngày kể từ ngày 15 tháng 3") == [Quantity(30, "ngay")]
    # khoảng trong chữ luật — Điều 13 Văn bản hợp nhất 27/2026/VBHN-NĐ-BTC
    clause_3 = "Phạt tiền từ 5.000.000 đồng đến 8.000.000 đồng đối với hành vi nộp hồ sơ khai thuế quá thời hạn từ 31 ngày đến 60 ngày"
    assert Range(31, 60, "ngay") in find_ranges(clause_3) and Range(5e6, 8e6, "dong") in find_ranges(clause_3)
    point_a = "Nộp hồ sơ khai thuế quá thời hạn từ 61 ngày đến 90 ngày;"
    assert find_ranges(point_a) == [Range(61, 90, "ngay")]
    assert Range(61, 90, "ngay").contains(Quantity(75, "ngay")) and not Range(31, 60, "ngay").contains(Quantity(75, "ngay"))
    assert not Range(61, 90, "ngay").contains(Quantity(75, "thang")), "khác đơn vị không so"
    above = find_ranges("doanh thu từ trên 20 triệu đồng đến 50 triệu đồng")
    assert above == [Range(20e6, 50e6, "dong", low_open=True)], above
    assert not above[0].contains(Quantity(20e6, "dong")) and above[0].contains(Quantity(50e6, "dong"))
    assert find_ranges("quá thời hạn trên 90 ngày") == [Range(90, None, "ngay", low_open=True)]
    assert find_ranges("doanh thu từ 1 tỷ đồng trở xuống") == [Range(None, 1e9, "dong")]
    assert find_ranges("phạt từ 5 đến 8 triệu đồng") == [Range(5e6, 8e6, "dong")], "đầu dưới không ghi đơn vị"
    assert Range(61, 90, "ngay").describe() == "từ 61 đến 90 ngày"
    assert Range(5e6, 8e6, "dong").describe() == "từ 5 triệu đến 8 triệu đồng"
    assert FOOTNOTE_MARK.sub("", "b)[85] Mức 01 tỷ đồng[3]") == "b) Mức 01 tỷ đồng"
    print("PASS")


if __name__ == "__main__":
    self_check()
