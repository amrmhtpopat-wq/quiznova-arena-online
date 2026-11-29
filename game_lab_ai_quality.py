"""Source-grounding for TAG LAB AI questions.

No model output is trusted as a citation: the quote must be found on the
claimed page of the teacher's saved book. Pure helpers; no API calls.
"""
from __future__ import annotations
import re
import unicodedata
from collections import Counter


def _plain(value):
    text=unicodedata.normalize('NFKC',str(value or ''))
    # Arabic hamza/alef and alef-maqsura orthography can vary between PDF
    # extraction and Gemini copies; this is character normalization, not fuzzy
    # evidence matching or permission to paraphrase the book.
    text=text.translate(str.maketrans({'أ':'ا','إ':'ا','آ':'ا','ٱ':'ا','ى':'ي'}))
    text=re.sub(r'[\u064b-\u065f\u0670\u0640\u200b-\u200d]','',text)
    return re.sub(r'[^\w\u0621-\u064a]+',' ',text,flags=re.UNICODE).strip().casefold()


def selected_ai_source(book,start,end,decode_pages,max_chars=26000,max_pages=25):
    pages=decode_pages(book['page_data'],[])
    try:
        a=int(start or 1)
        b=int(end or len(pages))
    except (TypeError,ValueError,OverflowError):
        raise ValueError('invalid_pages')
    if a<1 or b<a or b>len(pages):
        raise ValueError('invalid_pages')
    chosen=[p for p in pages if a<=int(p['p'])<=b and str(p.get('text') or '').strip()]
    if not chosen:
        raise ValueError('empty_pages')
    if len(chosen)>max_pages:
        raise ValueError('ai_too_many_pages')
    per_page=max(300,(max_chars-24*len(chosen))//len(chosen))
    fragments=['[صفحة '+str(p['p'])+']\n'+str(p['text'])[:per_page] for p in chosen]
    return '\n\n'.join(fragments)[:max_chars],chosen


def source_evidence_bank(selected_pages,max_chars=24000,max_quote_chars=215):
    """Immutable, page-bound excerpts the model can reference by ID.

    IDs and excerpts are created by the server from the teacher's saved text,
    not from model-written quotations. Each excerpt is a literal page span.
    The budget is bounded and shared across selected pages.
    """
    chosen=[p for p in selected_pages if str(p.get('text') or '').strip()]
    if not chosen:return '',{}
    quota=max(300,int(max_chars)//len(chosen)-50)
    catalog={}
    display=[]
    for item in chosen:
        page=int(item['p'])
        source=str(item.get('text') or '')[:quota]
        pos=0
        index=0
        while pos<len(source):
            # Favor a sentence boundary after the minimum useful excerpt.
            upper=min(len(source),pos+max_quote_chars)
            cut=upper
            if upper<len(source):
                stops=[source.rfind(mark,pos+85,upper) for mark in ('.','؟','؛','!')]
                last=max(stops)
                if last>=pos+85:
                    cut=last+1
                else:
                    last_space=source.rfind(' ',pos+100,upper)
                    if last_space>=pos+100:cut=last_space
            excerpt=source[pos:cut].strip()
            pos=cut
            if len(_plain(excerpt))<28:continue
            index+=1
            identifier='P'+str(page)+'-E'+str(index)
            catalog[identifier]={'page':page,'quote':excerpt}
            display.append(identifier+' | صفحة '+str(page)+' | '+excerpt)
    return '\n'.join(display),catalog


def verify_ai_rows(raw_rows,selected_pages,maximum,return_reasons=False,evidence_bank=None):
    """Only retain questions with a literal quote on the stated source page."""
    sources={int(p['p']):_plain(p['text']) for p in selected_pages}
    found=[]
    seen=set()
    reasons=Counter()
    for row in raw_rows[:max(0,int(maximum))*3]:
        if not isinstance(row,dict):
            reasons['invalid_structure']+=1
            continue
        q=str(row.get('q') or '').strip()[:200]
        a=str(row.get('a') or '').strip()[:100]
        quote=str(row.get('sourceQuote') or '').strip()[:240]
        try:page=int(row.get('sourcePage'))
        except (ValueError,TypeError,OverflowError):
            reasons['invalid_source_page']+=1
            continue
        if page not in sources:
            reasons['invalid_source_page']+=1
            continue
        evidence_id=str(row.get('sourceEvidenceId') or '').strip()[:32]
        if evidence_id:
            # Model-chosen ID is merely a lookup request. The server supplies
            # the quote from its own saved book and checks its original page.
            entry=(evidence_bank or {}).get(evidence_id)
            if not entry or int(entry['page'])!=page:
                reasons['invalid_evidence_id']+=1
                continue
            quote=entry['quote']
            # Basic independent relevance check, not a claim that the answer
            # or distractors have been semantically fact-checked.
            ignored={'ما','ماذا','كيف','لماذا','هل','اي','من','عن',
                     'الي','الى','في','على','هذا','هذه','ذلك','اختر',
                     'الاجابة','الصحيحة','السؤال','مع','حسب','الدرس'}
            terms={t for t in _plain(q+' '+a).split()
                   if len(t)>=4 and t not in ignored}
            if terms and not terms.intersection(_plain(quote).split()):
                reasons['evidence_unrelated']+=1
                continue
        normalized=_plain(quote)
        if not (8<=len(q)<=200 and 2<=len(a)<=100 and 14<=len(normalized)<=240):
            reasons['incomplete_question_or_quote']+=1
            continue
        if normalized not in sources[page]:
            reasons['source_quote_mismatch']+=1
            continue
        signature=_plain(q)
        if signature in seen:
            reasons['duplicate']+=1
            continue
        group=str(row.get('g') or '').strip()[:60] or ('صفحة '+str(page))
        question_type=str(row.get('questionType') or 'short').strip()
        if question_type not in ('mcq','true_false','short'):
            question_type='short'
        level=str(row.get('difficulty') or 'medium').strip()
        if level not in ('easy','medium','hard'):level='medium'
        question={'q':q,'a':a,'g':group,'sourcePage':page,
                  'sourceQuote':quote,'origin':'ai','questionType':question_type,
                  'difficulty':level}
        if evidence_id:question['sourceEvidenceId']=evidence_id
        explanation=str(row.get('explanation') or '').strip()[:240]
        if explanation:question['explanation']=explanation
        if question_type=='mcq':
            choices=row.get('choices')
            if not isinstance(choices,list) or len(choices)!=4:
                reasons['invalid_choices']+=1
                continue
            choices=[str(v).strip()[:100] for v in choices]
            if any(not v for v in choices):
                reasons['invalid_choices']+=1
                continue
            if len({v.casefold() for v in choices})!=4:
                reasons['invalid_choices']+=1
                continue
            if sum(v.casefold()==a.casefold() for v in choices)!=1:
                reasons['invalid_choices']+=1
                continue
            question['choices']=choices
        elif question_type=='true_false':
            if a not in ('صح','خطأ'):
                reasons['invalid_answer']+=1
                continue
            question['choices']=['صح','خطأ']
        seen.add(signature)
        found.append(question)
        if len(found)>=maximum:
            break
    # Distribute the retained questions across the pages when possible.
    buckets={}
    for row in found:
        buckets.setdefault(row['sourcePage'],[]).append(row)
    balanced=[]
    while len(balanced)<len(found):
        for page in sorted(buckets):
            if buckets[page]:
                balanced.append(buckets[page].pop(0))
    return (balanced,dict(reasons)) if return_reasons else balanced
