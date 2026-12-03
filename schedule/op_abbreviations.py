"""현황판 수술명 줄임말. 화면에 보일 때만 줄이고, 저장된 수술명은 그대로.

사용자마다 자기 목록(OpAbbreviationSet)을 가지며, 아직 고친 적이 없으면 아래 기본 목록을 씀.
표현(phrase)은 대소문자·띄어쓰기·하이픈 차이를 무시하고 수술명 안에서 찾아 바꿈 (긴 표현부터).
"""

DEFAULT_ABBREVIATIONS = [
    ("Total knee replacement arthroplasty", "TKRA"),
    ("Total knee arthroplasty", "TKRA"),
    ("Total knee replacement", "TKRA"),
    ("Total hip replacement arthroplasty", "THRA"),
    ("Total hip arthroplasty", "THRA"),
    ("Total hip replacement", "THRA"),
    ("Reverse total shoulder arthroplasty", "RTSA"),
    ("Open reduction and internal fixation", "ORIF"),
    ("Open reduction internal fixation", "ORIF"),
    ("Closed reduction and internal fixation", "CRIF"),
    ("Closed reduction internal fixation", "CRIF"),
    ("Closed reduction and percutaneous pinning", "CRPP"),
    ("Anterior cruciate ligament reconstruction", "ACLR"),
    ("Rotator cuff repair", "RCR"),
    ("Posterior lumbar interbody fusion", "PLIF"),
    ("Transforaminal lumbar interbody fusion", "TLIF"),
    ("Anterior cervical discectomy and fusion", "ACDF"),
    ("Breast conserving surgery", "BCS"),
    ("Modified radical mastectomy", "MRM"),
    ("Sentinel lymph node biopsy", "SLNB"),
    ("Laparoscopic cholecystectomy", "Lap chole"),
    ("Laparoscopic appendectomy", "Lap appe"),
    ("Pylorus preserving pancreaticoduodenectomy", "PPPD"),
    ("Low anterior resection", "LAR"),
    ("Abdominoperineal resection", "APR"),
    ("Endoscopic submucosal dissection", "ESD"),
    ("Endoscopic retrograde cholangiopancreatography", "ERCP"),
    ("Percutaneous endoscopic gastrostomy", "PEG"),
    ("Video assisted thoracoscopic surgery", "VATS"),
    ("Off pump coronary artery bypass", "OPCAB"),
    ("Coronary artery bypass grafting", "CABG"),
    ("Coronary artery bypass graft", "CABG"),
    ("Mitral valve replacement", "MVR"),
    ("Aortic valve replacement", "AVR"),
    ("Transcatheter aortic valve implantation", "TAVI"),
    ("Transcatheter aortic valve replacement", "TAVI"),
    ("Endovascular aneurysm repair", "EVAR"),
    ("Arteriovenous fistula", "AVF"),
    ("Ventriculoperitoneal shunt", "VP shunt"),
    ("Transurethral resection of bladder tumor", "TURBT"),
    ("Transurethral resection of prostate", "TURP"),
    ("Percutaneous nephrolithotomy", "PCNL"),
    ("Retrograde intrarenal surgery", "RIRS"),
    ("Robot assisted laparoscopic radical prostatectomy", "RALP"),
    ("Total laparoscopic hysterectomy", "TLH"),
    ("Laparoscopy assisted vaginal hysterectomy", "LAVH"),
    ("Laparoscopic assisted vaginal hysterectomy", "LAVH"),
    ("Total abdominal hysterectomy", "TAH"),
    ("Bilateral salpingo oophorectomy", "BSO"),
    ("Cesarean section", "C/S"),
    ("Caesarean section", "C/S"),
    ("Dilatation and curettage", "D&C"),
    ("Functional endoscopic sinus surgery", "FESS"),
    ("Endoscopic sinus surgery", "ESS"),
    ("Tonsillectomy and adenoidectomy", "T&A"),
    ("Laparoscopic", "Lap"),
    ("Robot assisted", "Robotic"),
]

MAX_ITEMS = 300
PHRASE_MAX = 100
ABBR_MAX = 30


def default_items():
    return [{"phrase": p, "abbr": a} for p, a in DEFAULT_ABBREVIATIONS]


def items_for(user):
    from .models import OpAbbreviationSet
    row = OpAbbreviationSet.objects.filter(user=user).first()
    return list(row.items) if row else default_items()


def normalize(text):
    """비교용: 대소문자 · 띄어쓰기 · 하이픈 차이 무시."""
    return " ".join(str(text or "").replace("-", " ").lower().split())
