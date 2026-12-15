"""Import GeoNames admin1CodesASCII.txt into geo.admin1_regions.

Place the official GeoNames file at data/geonames/raw/admin1CodesASCII.txt,
then run: python tools/import_admin1_regions.py
"""
import csv, os
from pathlib import Path
import psycopg
from dotenv import load_dotenv
ROOT=Path(__file__).resolve().parents[1]
load_dotenv(ROOT/".env")
DB=os.getenv("DATABASE_URL")
SOURCE=ROOT/"data"/"geonames"/"raw"/"admin1CodesASCII.txt"
DDL="""CREATE SCHEMA IF NOT EXISTS geo;
CREATE TABLE IF NOT EXISTS geo.admin1_regions (
 admin1_code TEXT PRIMARY KEY, country_code CHAR(2) NOT NULL,
 name TEXT NOT NULL, ascii_name TEXT NOT NULL, geoname_id BIGINT,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW());
CREATE INDEX IF NOT EXISTS idx_admin1_region_name ON geo.admin1_regions (LOWER(name));
CREATE INDEX IF NOT EXISTS idx_admin1_region_country ON geo.admin1_regions(country_code);"""
def main():
 if not DB: raise RuntimeError("DATABASE_URL not found in .env")
 if not SOURCE.exists(): raise FileNotFoundError(f"Download the official GeoNames admin1CodesASCII.txt and place it at {SOURCE}")
 rows=[]
 with SOURCE.open(encoding="utf-8",newline="") as f:
  for line,row in enumerate(csv.reader(f,delimiter="\t"),1):
   if len(row)!=4: continue
   code,name,ascii_name,geoid=row
   if "." not in code or not name.strip(): continue
   country,admin=code.split(".",1)
   rows.append((code,country.upper(),name.strip(),ascii_name.strip() or name.strip(),int(geoid) if geoid.isdigit() else None))
 with psycopg.connect(DB) as conn:
  with conn.cursor() as cur:
   cur.execute(DDL)
   cur.executemany("""INSERT INTO geo.admin1_regions(admin1_code,country_code,name,ascii_name,geoname_id) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(admin1_code) DO UPDATE SET country_code=EXCLUDED.country_code,name=EXCLUDED.name,ascii_name=EXCLUDED.ascii_name,geoname_id=EXCLUDED.geoname_id""",rows)
 print(f"Imported/updated {len(rows):,} administrative regions.")
if __name__=="__main__": main()
