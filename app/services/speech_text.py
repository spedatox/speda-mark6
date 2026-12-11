# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Retained deterministic speech preparation, without a model rewrite pass.

Two things a voice engine cannot be trusted with are settled here, before any
provider sees the text:

* Which language the sentence is actually in. The client's language toggle is a
  UI preference; an agent answers in whatever language the conversation is in,
  often switching sentence by sentence. A statistical language identifier
  (lingua, Turkish vs English n-gram models, not word lists) reads the text;
  the requested locale stands only when the text is too short to tell.
* How digits are read. ElevenLabs' normaliser reads "7. günü" as "seventh
  günü" and multilingual_v2 accepts no language hint at all, so Turkish digits
  are spelled out in Turkish words here: cardinals, ordinals ("7." → yedinci),
  decimals, percentages, dates, clock times and currency amounts. English
  clock times ("09:00") get the same, since zero-padded digits trip the engine.
"""
import re
from functools import lru_cache
from xml.sax.saxutils import escape,quoteattr

MAX_CHARS=3000
DETECT_CONFIDENCE=0.9
DEFAULT_REGION={'tr':'tr-TR','en':'en-US'}

ONES=['','bir','iki','üç','dört','beş','altı','yedi','sekiz','dokuz']
TENS=['','on','yirmi','otuz','kırk','elli','altmış','yetmiş','seksen','doksan']
SCALES=[(10**12,'trilyon'),(10**9,'milyar'),(10**6,'milyon'),(1000,'bin')]
# The ordinal of a Turkish number only changes its last word.
ORDINAL={'sıfır':'sıfırıncı','bir':'birinci','iki':'ikinci','üç':'üçüncü','dört':'dördüncü','beş':'beşinci',
    'altı':'altıncı','yedi':'yedinci','sekiz':'sekizinci','dokuz':'dokuzuncu','on':'onuncu','yirmi':'yirminci',
    'otuz':'otuzuncu','kırk':'kırkıncı','elli':'ellinci','altmış':'altmışıncı','yetmiş':'yetmişinci',
    'seksen':'sekseninci','doksan':'doksanıncı','yüz':'yüzüncü','bin':'bininci','milyon':'milyonuncu',
    'milyar':'milyarıncı','trilyon':'trilyonuncu'}
MONTHS=['','Ocak','Şubat','Mart','Nisan','Mayıs','Haziran','Temmuz','Ağustos','Eylül','Ekim','Kasım','Aralık']
CURRENCY={'₺':'lira','TL':'lira','$':'dolar','€':'avro','£':'sterlin'}
LIMIT=10**15
MARK='\x00'


def _below_thousand(n):
    hundreds,rest=divmod(n,100)
    words=[] if not hundreds else (['yüz'] if hundreds==1 else [ONES[hundreds],'yüz'])
    return words+[w for w in (TENS[rest//10],ONES[rest%10]) if w]


def turkish_cardinal(n):
    if n==0: return 'sıfır'
    if n<0: return 'eksi '+turkish_cardinal(-n)
    if n>=LIMIT: return ' '.join(ONES[int(d)] or 'sıfır' for d in str(n))
    words=[]
    for size,name in SCALES:
        count,n=divmod(n,size)
        if count: words+=([name] if count==1 and name=='bin' else _below_thousand(count)+[name])
    return ' '.join(words+_below_thousand(n))


def turkish_ordinal(n):
    words=turkish_cardinal(n).split(' ')
    words[-1]=ORDINAL.get(words[-1],words[-1])
    return ' '.join(words)


def _integer(digits):
    """'66.060' or '66060' (Turkish thousands dots) as an int."""
    return int(digits.replace('.',''))


def _decimal(whole,fraction):
    lead=len(fraction)-len(fraction.lstrip('0'))
    tail=fraction.lstrip('0')
    spoken=['sıfır']*lead+([turkish_cardinal(int(tail))] if tail else [])
    return turkish_cardinal(_integer(whole))+' virgül '+' '.join(spoken)


NUMBER=r'\d{1,3}(?:\.\d{3})+|\d+'
AMOUNT=rf'(?P<whole>{NUMBER})(?:,(?P<fraction>\d+))?'


def _amount(m):
    return _decimal(m['whole'],m['fraction']) if m['fraction'] else turkish_cardinal(_integer(m['whole']))


def verbalize_turkish(text):
    """Spell out every digit run of a Turkish sentence in Turkish words."""
    def said(fn):
        # Each spelled-out number ends in a marker, so only its own suffix
        # apostrophe is dropped, never one after a name ("Kahoot'un").
        return lambda m:(lambda words:words if words==m[0] else words+MARK)(fn(m))
    def date(m):
        day,month,year=int(m[1]),int(m[2]),m[3]
        if not (1<=day<=31 and 1<=month<=12): return m[0]
        return f'{turkish_cardinal(day)} {MONTHS[month]}'+(f' {turkish_cardinal(int(year))}' if year else '')
    def clock(m):
        hour,minute=int(m[1]),int(m[2])
        if hour>23 or minute>59: return m[0]
        if not minute: return turkish_cardinal(hour)
        return turkish_cardinal(hour)+' '+('sıfır ' if minute<10 else '')+turkish_cardinal(minute)
    def money_before(m): return _amount(m)+' '+CURRENCY[m['symbol']]
    def money_after(m): return _amount(m)+' '+CURRENCY[m['unit']]
    # "v2", "S24", "5kg": a number glued to letters is still read on its own.
    out=re.sub(r'(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])',' ',text)
    out=re.sub(r'(?<![\d.,])(\d{1,2})[./](\d{1,2})[./](\d{4})?(?![\d.,]*\d)',said(date),out)
    out=re.sub(r'(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])',said(clock),out)
    out=re.sub(rf'%\s?{AMOUNT}',said(lambda m:'yüzde '+_amount(m)),out)
    out=re.sub(rf'(?P<symbol>[₺$€£])\s?{AMOUNT}',said(money_before),out)
    out=re.sub(rf'{AMOUNT}\s?(?P<unit>[₺$€£]|TL\b)',said(money_after),out)
    # "7. günü": a number with a full stop followed by a lowercase word is an
    # ordinal in Turkish; before a capital or the end it ends the sentence.
    out=re.sub(rf'(?<![\d.,])(?P<n>{NUMBER})\.(?=\s+[a-zçğıöşü]|[\'’][a-zçğıöşü])',said(lambda m:turkish_ordinal(_integer(m['n']))),out)
    # "3.14" or "2.5" is not Turkish thousands grouping: a point-separated
    # version or English-style decimal, read part by part.
    out=re.sub(r'(?<![\d.,])\d+(?:\.\d+)+(?!\d|[.,]\d)',
        said(lambda m:' nokta '.join(turkish_cardinal(int(p)) for p in m[0].split('.')) if not re.fullmatch(NUMBER,m[0]) else m[0]),out)
    out=re.sub(rf'(?<![\d.,]){AMOUNT}(?![\d])',said(_amount),out)
    # "2026'da" → "iki bin yirmi altıda": the suffix was already chosen for the
    # spoken form, so it joins the last word once the apostrophe goes.
    return re.sub(MARK+r"['’](?=[a-zçğıöşü])",'',out).replace(MARK,'')


EN_ONES=['zero','one','two','three','four','five','six','seven','eight','nine','ten','eleven','twelve',
    'thirteen','fourteen','fifteen','sixteen','seventeen','eighteen','nineteen']
EN_TENS={2:'twenty',3:'thirty',4:'forty',5:'fifty'}


def _english_below_sixty(n):
    if n<20: return EN_ONES[n]
    return EN_TENS[n//10]+('-'+EN_ONES[n%10] if n%10 else '')


def verbalize_english_times(text):
    """Clock times as an English speaker says them: 09:00 → nine o'clock,
    14:30 → two thirty PM, 09:05 → nine oh five. The engine reads other
    English numbers well; zero-padded clock digits are what it stumbles on."""
    def clock(m):
        hour,minute,suffix=int(m['h']),int(m['m']),m['ampm']
        if hour>23 or minute>59: return m[0]
        if suffix is None and hour==0 and minute==0: return 'midnight'
        if suffix is None and hour==12 and minute==0: return 'noon'
        twelve=hour%12 or 12
        said=EN_ONES[twelve] if twelve<20 else _english_below_sixty(twelve)
        if minute==0: said+=" o'clock" if suffix is None and hour<13 else ''
        else: said+=' '+('oh '+EN_ONES[minute] if minute<10 else _english_below_sixty(minute))
        if suffix: said+=' '+suffix.replace('.','').upper()
        elif hour>=13: said+=' PM'
        return said
    return re.sub(r'(?<![\d:])(?P<h>[01]?\d|2[0-3]):(?P<m>[0-5]\d)(?![\d:])(?:\s?(?P<ampm>[AaPp]\.?[Mm])(?![A-Za-z]))?',clock,text)


@lru_cache(maxsize=1)
def _detector():
    from lingua import Language,LanguageDetectorBuilder
    return LanguageDetectorBuilder.from_languages(Language.TURKISH,Language.ENGLISH).build()


def text_language(text,requested):
    """The locale the text is written in, or `requested` when it cannot tell."""
    base=requested.split('-')[0].lower()
    if base not in DEFAULT_REGION: return requested
    sample=re.sub(r'https?://\S+|\S+@\S+|[\d\W_]+',' ',text).strip()
    if not sample: return requested
    best=max(_detector().compute_language_confidence_values(sample),key=lambda c:c.value)
    found='tr' if best.language.name=='TURKISH' else 'en'
    if best.value<DETECT_CONFIDENCE or found==base: return requested
    return DEFAULT_REGION[found]


def prepare_for_speech(text,requested_locale):
    """Markdown-free text in its own language, with Turkish digits spelled out."""
    spoken=strip_for_speech(text,requested_locale)
    locale=text_language(spoken,requested_locale)
    if locale!=requested_locale: spoken=strip_for_speech(text,locale)
    if locale.lower().startswith('tr'): spoken=verbalize_turkish(spoken)
    elif locale.lower().startswith('en'): spoken=verbalize_english_times(spoken)
    return spoken,locale


def strip_for_speech(text,locale='tr-TR'):
    code,table=('kod atlandı','tablo atlandı') if locale.lower().startswith('tr') else ('code omitted','table omitted')
    out=re.sub(r'```[\s\S]*?```',' '+code+' ',text)
    out=re.sub(r'(?:^[ \t]*\|.*\|[ \t]*$\n?)+',' '+table+' ',out,flags=re.M)
    out=re.sub(r'`([^`]*)`',r'\1',out)
    out=re.sub(r'!\[[^\]]*\]\([^)]*\)',' ',out)
    out=re.sub(r'\[([^\]]+)\]\([^)]*\)',r'\1',out)
    out=re.sub(r'^\s{0,3}#{1,6}\s*','',out,flags=re.M)
    out=re.sub(r'^\s{0,3}>\s?','',out,flags=re.M)
    out=re.sub(r'^\s*[-*+]\s+','',out,flags=re.M)
    out=re.sub(r'[*_]{1,3}([^*_]+)[*_]{1,3}',r'\1',out)
    return re.sub(r'\n{3,}','\n\n',re.sub(r'[ \t]{2,}',' ',out)).strip()


def build_ssml(text,voice,locale):
    return f'<speak version="1.0" xml:lang={quoteattr(locale)}><voice name={quoteattr(voice)}>{escape(text)}</voice></speak>'


def parse_voice_ref(ref):
    parts=ref.split(':')
    if parts[0] in {'openai','elevenlabs'} and len(parts)==3: return tuple(parts)
    if parts[0]=='azure' and len(parts)==2: return 'azure','neural',parts[1]
    if parts[0]=='azure' and len(parts)==3 and parts[1]=='neural': return tuple(parts)
    if len(parts)==1: return 'azure','neural',ref
    raise ValueError('Use provider:model:voice, or an Azure voice name')
