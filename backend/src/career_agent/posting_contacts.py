"""Extract only profile links explicitly displayed in a posting's hiring-team section."""
from urllib.parse import urlsplit


def validate_contacts(rows, source_url):
    result=[]
    for row in rows[:10]:
        url=row.get('url','');p=urlsplit(url)
        name=row.get('name','').strip()
        if p.scheme=='https' and p.hostname in ('linkedin.com','www.linkedin.com') and p.path.startswith('/in/') and name and url not in {r['url'] for r in result}:
            result.append({'name':name[:160],'url':url,'source_url':source_url,'evidence':'Linked from the posting hiring-team section','role':'not independently verified'})
    return result


def capture(page):
    rows=page.evaluate('''() => {
      const h=[...document.querySelectorAll('h2,h3,h4')].find(e=>/^(meet the hiring team|meet your hiring team)$/i.test(e.innerText.trim()));
      if(!h)return [];
      const section=h.closest('section')||h.parentElement?.parentElement;
      return [...(section?.querySelectorAll('a[href*="/in/"]')||[])].map(a=>({name:a.innerText.trim().split('\\n')[0],url:a.href}));
    }''')
    return validate_contacts(rows,page.url)
