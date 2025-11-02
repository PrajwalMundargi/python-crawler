import os
import json
import time
import requests
import psycopg2
from psycopg2.extras import execute_values
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from datetime import datetime


load_dotenv()
DATABASE_URI = os.getenv("DATABASE_URI")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")

if not DATABASE_URI:
    raise RuntimeError("DATABASE_URI not set in .env file")


def connect_db():
    try:
        conn = psycopg2.connect(DATABASE_URI)
        print("Connected to PostgreSQL database.")
        return conn
    except Exception as e:
        raise RuntimeError(f"Database connection failed: {e}")

def create_table(conn):
    with conn.cursor() as cur:
        cur.execute("""
        CREATE TABLE IF NOT EXISTS gsoc_organizations (
            id SERIAL PRIMARY KEY,
            slug TEXT UNIQUE,
            name TEXT,
            logo_url TEXT,
            website_url TEXT,
            tagline TEXT,
            contact_links JSONB,
            date_created TIMESTAMP,
            tech_tags JSONB,
            topic_tags JSONB,
            categories JSONB,
            program_slug TEXT,
            logo_bg_color TEXT,
            description_html TEXT,
            ideas_list_url TEXT,
            github_url TEXT,
            github_followers INT,
            github_repos INT,
            github_bio TEXT,
            year INT,
            fetched_at TIMESTAMP DEFAULT NOW()
        );
        """)
        conn.commit()
        print("Table 'gsoc_organizations' ready.")


def fetch_gsoc_orgs(year):
    url = f"https://summerofcode.withgoogle.com/api/archive/programs/{year}/organizations/"
    print(f"\nFetching organizations for {year}...")

    try:
        res = requests.get(url, timeout=20)
        if res.status_code != 200:
            print(f"Failed to fetch {year}: HTTP {res.status_code}")
            return []
        data = res.json()
        if isinstance(data, list):
            return data
        elif isinstance(data, dict):
            return data.get("results") or data.get("organizations") or []
        return []
    except Exception as e:
        print(f" Error fetching data for {year}: {e}")
        return []


def find_github_url(org):
    links = org.get("contact_links", []) or []
    for link in links:
        val = link.get("value", "")
        if "github.com" in val.lower():
            return val

    site = org.get("website_url")
    if site and "github.com" in site.lower():
        return site

    if site:
        try:
            resp = requests.get(site, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "html.parser")
                for a in soup.find_all("a", href=True):
                    if "github.com" in a["href"].lower():
                        return a["href"]
        except Exception:
            pass
    return None


def fetch_github_data(url):
    if not url:
        return url, None, None, None
    parts = url.rstrip("/").split("/")
    if len(parts) < 4:
        return url, None, None, None
    username = parts[3]
    api = f"https://api.github.com/users/{username}"
    headers = {"User-Agent": "Mozilla/5.0"}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"

    try:
        r = requests.get(api, headers=headers, timeout=10)
        if r.status_code == 200:
            d = r.json()
            return url, d.get("followers"), d.get("public_repos"), d.get("bio")
    except Exception:
        pass
    return url, None, None, None


def save_orgs(conn, orgs, year):
    if not orgs:
        print(f"No organizations found for {year}.")
        return

    rows = []
    for idx, org in enumerate(orgs, 1):
        if not org.get("slug"):
            continue
        github_url = find_github_url(org)
        github_url, followers, repos, bio = fetch_github_data(github_url)
        rows.append((
            org.get("slug"),
            org.get("name"),
            org.get("logo_url"),
            org.get("website_url"),
            org.get("tagline"),
            json.dumps(org.get("contact_links", [])),
            org.get("date_created"),
            json.dumps(org.get("tech_tags", [])),
            json.dumps(org.get("topic_tags", [])),
            json.dumps(org.get("categories", [])),
            org.get("program_slug"),
            org.get("logo_bg_color"),
            org.get("description_html"),
            org.get("ideas_list_url"),
            github_url,
            followers,
            repos,
            bio,
            year,
            datetime.utcnow()
        ))
        print(f"[{idx}/{len(orgs)}] {org.get('name')} ({year}) → GitHub: {github_url}")
        time.sleep(0.7)  # mild delay for API limits

    query = """
    INSERT INTO gsoc_organizations (
        slug, name, logo_url, website_url, tagline, contact_links,
        date_created, tech_tags, topic_tags, categories, program_slug,
        logo_bg_color, description_html, ideas_list_url,
        github_url, github_followers, github_repos, github_bio, year, fetched_at
    ) VALUES %s
    ON CONFLICT (slug) DO UPDATE SET
        name = EXCLUDED.name,
        logo_url = EXCLUDED.logo_url,
        website_url = EXCLUDED.website_url,
        tagline = EXCLUDED.tagline,
        contact_links = EXCLUDED.contact_links,
        date_created = EXCLUDED.date_created,
        tech_tags = EXCLUDED.tech_tags,
        topic_tags = EXCLUDED.topic_tags,
        categories = EXCLUDED.categories,
        program_slug = EXCLUDED.program_slug,
        logo_bg_color = EXCLUDED.logo_bg_color,
        description_html = EXCLUDED.description_html,
        ideas_list_url = EXCLUDED.ideas_list_url,
        github_url = EXCLUDED.github_url,
        github_followers = EXCLUDED.github_followers,
        github_repos = EXCLUDED.github_repos,
        github_bio = EXCLUDED.github_bio,
        year = EXCLUDED.year,
        fetched_at = EXCLUDED.fetched_at;
    """

    try:
        with conn.cursor() as cur:
            execute_values(cur, query, rows)
        conn.commit()
        print(f"Inserted/updated {len(rows)} organizations for {year}.")
    except Exception as e:
        conn.rollback()
        print(f"Insert failed for {year}: {e}")


if __name__ == "__main__":
    conn = connect_db()
    create_table(conn)

    for year in range(2020, 2026):
        all_orgs = fetch_gsoc_orgs(year)
        total = len(all_orgs)
        print(f"Total organizations fetched for {year}: {total}")

        if total == 0:
            print(f"Skipping {year} — no data fetched.")
            continue

        print(f"Saving all organizations for {year} in batches of 10.\n")

        for i in range(0, len(all_orgs), 10):
            batch = all_orgs[i:i+10]
            print(f"Batch {i//10 + 1} → Saving orgs {i+1} to {i+len(batch)}")
            save_orgs(conn, batch, year)
            print(" Waiting 5 seconds before next batch...\n")
            time.sleep(5)

    conn.close()
    print("\n Database connection closed. All organizations (2020–2025) saved successfully.")
