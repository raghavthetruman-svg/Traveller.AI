"""Heading-aware Wikivoyage ingestion into PostgreSQL/pgvector."""
import argparse, hashlib, json, os, re, sys
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "data" / "rag_sources" / "wikivoyage"
load_dotenv(ROOT / ".env", override=False)
DB = os.getenv("DATABASE_URL")
MODEL = "sentence-transformers/all-MiniLM-L6-v2"
MIN_CHARS, WORDS, OVERLAP, DIM = 2000, 120, 20, 384

# Explicit mappings only. Unknown titles remain searchable but are not assigned
# an inferred country/region/city.
META = {
 "goa.json":("Goa","India","Goa",None), "switzerland.json":("Switzerland","Switzerland",None,None),
 "japan.json":("Japan","Japan",None,None), "georgia_country.json":("Georgia","Georgia",None,None),
 "south_india.json":("Southern India","India","Southern India",None),
 "mumbai.json":("Mumbai","India","Maharashtra","Mumbai"), "italy.json":("Italy","Italy",None,None),
 "california.json":("California","United States","California",None),
 "pacific_northwest.json":("Pacific Northwest","United States","Pacific Northwest",None),
 "united_kingdom.json":("United Kingdom","United Kingdom",None,None),
 "australia.json":("Australia","Australia",None,None), "new_zealand.json":("New Zealand","New Zealand",None,None),
 "lucerne.json":("Lucerne","Switzerland","Lucerne","Lucerne"),
 "interlaken.json":("Interlaken","Switzerland","Bernese Oberland","Interlaken"),
 "zurich.json":("Zurich","Switzerland","Zurich","Zurich"), "geneva.json":("Geneva","Switzerland","Geneva","Geneva"),
 "tokyo.json":("Tokyo","Japan","Tokyo","Tokyo"), "kyoto.json":("Kyoto","Japan","Kyoto","Kyoto"),
 "osaka.json":("Osaka","Japan","Osaka","Osaka"), "tbilisi.json":("Tbilisi","Georgia","Tbilisi","Tbilisi"),
 "batumi.json":("Batumi","Georgia","Adjara","Batumi"), "rome.json":("Rome","Italy","Lazio","Rome"),
 "florence.json":("Florence","Italy","Tuscany","Florence"), "venice.json":("Venice","Italy","Veneto","Venice"),
 "panaji.json":("Panaji","India","Goa","Panaji"), "margao.json":("Margao","India","Goa","Margao"),
 "kochi.json":("Kochi","India","Kerala","Kochi"), "munnar.json":("Munnar","India","Kerala","Munnar"),
 "mysore.json":("Mysore","India","Karnataka","Mysore"),
 "tamil_nadu.json":("Tamil Nadu","India","Tamil Nadu",None),
 "chennai.json":("Chennai","India","Tamil Nadu","Chennai"),
 "los_angeles.json":("Los Angeles","United States","California","Los Angeles"),
 "san_francisco.json":("San Francisco","United States","California","San Francisco"),
 "seattle.json":("Seattle","United States","Washington","Seattle"),
 "london.json":("London","United Kingdom","England","London"),
 "edinburgh.json":("Edinburgh","United Kingdom","Scotland","Edinburgh"),
 "sydney.json":("Sydney","Australia","New South Wales","Sydney"),
 "melbourne.json":("Melbourne","Australia","Victoria","Melbourne"),
 "auckland.json":("Auckland","New Zealand","Auckland Region","Auckland"),
 "queenstown_new_zealand.json":("Queenstown","New Zealand","Otago","Queenstown"),
}
RULES = [
 ("getting_around",("get in","get around","transport","by train","by bus","by car","by plane","by boat")),
 ("attractions",("see","do","sights","museums","attractions","parks","mountains","beaches")),
 ("food",("eat","drink","food","restaurant","cuisine","bars")),
 ("accommodation",("sleep","stay","accommodation","hotels","hostels")),
 ("practical",("visitor information","visa","safety","health","money","currency","connect","cope")),
 ("culture",("understand","history","culture","people","language","religion","respect")),
 ("climate",("climate","weather","when to go","seasons")),
]
def clean(s): return re.sub(r"\s+"," ",s or "").strip()
def canonical(url):
 p=urlsplit(url.strip()); return urlunsplit((p.scheme.lower(),p.netloc.lower(),p.path.rstrip("/"),"",""))
def category(h):
 h=h.lower()
 for name, terms in RULES:
  if any(t in h for t in terms): return name
 return "general"

class Parser(HTMLParser):
 SKIP={"script","style","noscript","svg","nav","footer","button"}
 BLOCK={"p","li","blockquote","tr","div"}
 def __init__(self):
  super().__init__(convert_charrefs=True); self.skip=0; self.heading="Introduction"; self.hbuf=None; self.htag=None; self.buf=[]; self.blocks=[]
 def handle_starttag(self,tag,attrs):
  if tag in self.SKIP: self.skip+=1; return
  if self.skip:return
  if re.fullmatch(r"h[1-6]",tag): self.flush(); self.hbuf=[]; self.htag=tag
  elif tag in self.BLOCK or tag=="br": self.flush()
 def handle_endtag(self,tag):
  if tag in self.SKIP and self.skip: self.skip-=1; return
  if self.skip:return
  if self.hbuf is not None and tag==self.htag:
   h=clean(" ".join(self.hbuf))
   if h:self.heading=h
   self.hbuf=None; self.htag=None
  elif tag in self.BLOCK:self.flush()
 def handle_data(self,data):
  if self.skip:return
  v=clean(data)
  if v:
   (self.hbuf if self.hbuf is not None else self.buf).append(v)
 def flush(self):
  t=clean(" ".join(self.buf))
  if t:self.blocks.append((self.heading,t))
  self.buf=[]
 def result(self): self.flush(); return self.blocks

def split_words(text):
 w=text.split(); out=[]; start=0
 while start<len(w):
  end=min(start+WORDS,len(w)); out.append(" ".join(w[start:end]))
  if end==len(w):break
  start=max(start+1,end-OVERLAP)
 return out

def make_chunks(html):
 # The parser emits individual paragraphs/list items. Combine adjacent blocks
 # under the same heading before chunking to avoid tiny embedding records.
 p = Parser()
 p.feed(html or "")
 p.close()

 sections = []
 for heading, body in p.result():
  if sections and sections[-1][0] == heading:
   sections[-1][1].append(body)
  else:
   sections.append((heading, [body]))

 result = []
 for heading, paragraphs in sections:
  section_text = " ".join(paragraphs)
  for piece in split_words(section_text):
   result.append((f"Section: {heading}\n{piece}", category(heading)))
 return result

def timestamp(v):
 if not v:return None
 try:return datetime.fromisoformat(v.replace("Z","+00:00"))
 except (ValueError,AttributeError):return None

def vector_text(v):return "["+",".join(f"{float(x):.8f}" for x in v)+"]"

def main():
 ap=argparse.ArgumentParser()
 ap.add_argument("--dry-run",action="store_true")
 ap.add_argument("--limit",type=int,default=0)
 args=ap.parse_args()
 if not SOURCE_DIR.exists():raise FileNotFoundError(SOURCE_DIR)
 files=sorted(SOURCE_DIR.glob("*.json")); seen={}; ready=[]; skipped=[]
 for path in files:
  try:
   a=json.loads(path.read_text(encoding="utf-8"))
   content=a.get("content") or ""; html=a.get("raw_html") or ""
   if len(content)<MIN_CHARS:skipped.append((path.name,f"short/disambiguation ({len(content)} chars)"));continue
   needed=("source_name","source_title","source_url","source_license","source_license_url")
   missing=[k for k in needed if not a.get(k)]
   if missing:skipped.append((path.name,"missing "+", ".join(missing)));continue
   if not html.strip():skipped.append((path.name,"raw_html empty"));continue
   url=canonical(a["source_url"])
   if url in seen:skipped.append((path.name,f"duplicate URL; represented by {seen[url]}"));continue
   seen[url]=path.name
   chunks=make_chunks(html)
   if not chunks:skipped.append((path.name,"no readable HTML blocks"));continue
   meta=META.get(path.name,(a["source_title"],None,None,None))
   digest=hashlib.sha256((a["source_title"]+"\n"+content).encode()).hexdigest()
   ready.append((path,a,meta,chunks,digest))
  except Exception as e:skipped.append((path.name,f"error: {e}"))
 if args.limit:ready=ready[:args.limit]
 print(f"Files found: {len(files)} | eligible unique articles: {len(ready)}")
 for f,why in skipped:print(f"SKIP {f}: {why}")
 for p,a,m,c,h in ready:print(f"READY {p.name}: {len(c)} chunks | {m[0]} | {m[1] or 'country not mapped'}")
 print(f"Prepared chunks: {sum(len(x[3]) for x in ready)}")
 if args.dry_run:print("DRY RUN: no model loaded and no database writes.");return
 if not DB:raise RuntimeError("DATABASE_URL missing in .env")
 from sentence_transformers import SentenceTransformer
 model=SentenceTransformer(MODEL)
 if model.get_sentence_embedding_dimension()!=DIM:raise RuntimeError("Embedding model must return 384 dimensions.")
 inserted=unchanged=chunk_count=0
 with psycopg.connect(DB,connect_timeout=20) as conn:
  for path,a,m,chunks,digest in ready:
   texts=[x[0] for x in chunks]
   vecs=model.encode(texts,batch_size=32,show_progress_bar=False,normalize_embeddings=True,convert_to_numpy=True)
   dest,country,region,city=m
   try:
    with conn.cursor() as cur:
     cur.execute("SELECT content_hash FROM rag.documents WHERE source_name=%s AND source_url=%s",(a["source_name"],a["source_url"]))
     old=cur.fetchall()
     if old and all(x[0]==digest for x in old):
      unchanged+=1; conn.rollback(); print(f"UNCHANGED {path.name}");continue
     if old:cur.execute("DELETE FROM rag.documents WHERE source_name=%s AND source_url=%s",(a["source_name"],a["source_url"]))
     cur.execute("""INSERT INTO rag.documents(source_name,source_title,source_url,source_revision_id,source_license,source_license_url,source_history_url,destination_name,country,region,city,language,retrieved_at,source_updated_at,content_hash)
       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,COALESCE(%s,NOW()),%s,%s) RETURNING id""",
       (a["source_name"],a["source_title"],a["source_url"],a.get("source_revision_id"),a["source_license"],a["source_license_url"],a.get("source_history_url"),dest,country,region,city,a.get("language","en"),timestamp(a.get("retrieved_at")),timestamp(a.get("source_updated_at")),digest))
     doc=cur.fetchone()[0]
     rows=[]
     for i,((txt,cat),v) in enumerate(zip(chunks,vecs)):
      rows.append((doc,i,txt,vector_text(v),dest,country,region,city,cat,a["source_name"],a["source_title"],a["source_url"],a["source_license"],a["source_license_url"],a.get("source_revision_id")))
     cur.executemany("""INSERT INTO rag.chunks(document_id,chunk_index,content,embedding,destination_name,country,region,city,knowledge_category,source_name,source_title,source_url,source_license,source_license_url,source_revision_id)
       VALUES(%s,%s,%s,%s::vector,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",rows)
    conn.commit();inserted+=1;chunk_count+=len(chunks);print(f"STORED {path.name}: {len(chunks)} chunks")
   except Exception:
    conn.rollback();raise
 print(f"\\nINGESTION COMPLETE | inserted/replaced articles={inserted} | unchanged={unchanged} | chunks={chunk_count}")
if __name__=="__main__":
 try:main()
 except Exception as e:print(f"INGESTION FAILED: {e}",file=sys.stderr);sys.exit(1)
