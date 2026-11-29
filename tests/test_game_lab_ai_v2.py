"""TAG AI Book Engine V2: pure planning, independent audit and bounded orchestration.

These tests never use external Gemini calls, real students or production data.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# The existing platform security module requires initialized teacher tables.
# Isolate this contract test from production and initialize the local schema.
_test_db=tempfile.TemporaryDirectory()
os.environ.pop('DATABASE_URL',None)
os.environ['QUIZNOVA_SQLITE_PATH']=str(Path(_test_db.name)/'ai-v2.sqlite')
os.environ['QUIZNOVA_CLOUD']='1'
os.environ['QUIZNOVA_ALLOW_EPHEMERAL']='yes'
import platform_store as store
store.init()
from game_lab_ai_v2 import (
 page_segments,plan_batches,is_near_duplicate,review_verified_rows,
 distribute_by_pages,choose_repair_pages,report_coverage
)
import game_lab_pro as pro

PAGES=[{'p':i,'text':(
 'الدرس في الصفحة '+str(i)+': يشرح هذا النص المفاهيم الأساسية في الدراسة '
 'ويقدم تطبيقات مناسبة للطلبة ويعطي أمثلة مختلفة على استخدامها. ')*8}
 for i in range(1,26)]
BOOK={'id':'teacher-book-1','name':'كتاب تدريب.pdf','kind':'pdf','page_count':25,
      'section':'دروس التجربة','created_at':1,'page_data':'[]'}

def sample(i, page):
 return {'q':f'كيف نفهم مفهوم القيمة رقم {page} في المثال {i} من الدرس؟',
         'a':f'القيمة الصحيحة رقم {page}-{i}',
         'g':'درس القيم','sourcePage':page,'sourceQuote':PAGES[page-1]['text'][:110],
         'questionType':'mcq','difficulty':'medium','origin':'ai',
         'choices':['الخيار الأول','الخيار الثاني',f'القيمة الصحيحة رقم {page}-{i}','الخيار الرابع']}

class BookEngineV2Test(unittest.TestCase):
 def test_section_planning_covers_pages_without_extra_requests(self):
  sections=page_segments(PAGES)
  self.assertEqual(len(sections),7)
  self.assertEqual([p for block in sections for p in block['pages']],list(range(1,26)))
  batches=plan_batches(PAGES,20)
  self.assertEqual(len(batches),2)
  self.assertEqual([p for block in batches for p in block['pages']],list(range(1,26)))
  self.assertEqual(batches[0]['startPage'],1)
  self.assertEqual(batches[1]['endPage'],25)
  self.assertTrue(all(b['target']<=25 for b in batches))
  self.assertEqual(len(plan_batches(PAGES[:5],6)),1)
 def test_quality_rejects_repeats_and_weak_answer_choices(self):
  valid=sample(1,1)
  duplicate=dict(valid)
  invalid={**sample(2,2),'q':'أي إجراء يحمي بيانات الطلبة عند مشاركة الملفات المدرسية عبر الإنترنت؟',
           'choices':['الخيار الأول','كل ما سبق','الخيار الثالث','القيمة الصحيحة رقم 2-2']}
  rows,reasons=review_verified_rows([valid,duplicate,invalid],limit=10)
  self.assertEqual(len(rows),1)
  self.assertGreaterEqual(reasons['duplicate'],1)
  self.assertGreaterEqual(reasons['options'],1)
  self.assertTrue(rows[0]['sourceQuoteVerified'])
  self.assertEqual(rows[0]['reviewStatus'],'teacher_review_required')
  self.assertTrue(is_near_duplicate(valid['q'],duplicate['q']))
 def test_coverage_and_page_balance(self):
  rows=[sample(i,1) for i in range(4)]+[sample(9,5),sample(8,8)]
  result=distribute_by_pages(rows,4)
  self.assertEqual([x['sourcePage'] for x in result],[1,5,8,1])
  coverage=report_coverage(result,PAGES[:10])
  self.assertEqual(coverage['coveredPages'],3)
  self.assertEqual(coverage['extractablePages'],10)
 def test_retry_page_selection_prioritizes_uncovered(self):
  repair=choose_repair_pages(PAGES[:12],[sample(1,1),sample(2,2)])
  self.assertIsNotNone(repair)
  self.assertGreaterEqual(repair[0],3)
  self.assertLessEqual(repair[1]-repair[0],5)
 def test_orchestration_respects_call_budget_and_returns_provenance(self):
  seen=[]
  def fake_generate(_tid,settings):
   page=int(settings['startPage'])
   seen.append((page,settings['endPage'],settings['count']))
   results=[sample(i,page) for i in range(1,9)]
   return {'rows':results,'count':len(results),'proposedCount':len(results),'discardedCount':0}
  source=[p for p in PAGES[:18]]
  with (patch.object(pro,'require_book',return_value=BOOK),
        patch.object(pro,'selected_ai_source',return_value=('text',source)),
        patch.dict(os.environ,{'GEMINI_API_KEY':'mock-key'}),
        patch.object(pro,'ai_generate',side_effect=fake_generate)):
   result=pro.ai_generate_v2('teacher1',{
    'bookId':BOOK['id'],'startPage':1,'endPage':18,'count':12,'consent':True})
  self.assertLessEqual(len(seen),3)
  self.assertGreaterEqual(len(seen),2)
  self.assertLessEqual(len(seen),3)
  self.assertLessEqual(result['count'],12)
  self.assertTrue(all(row['reviewStatus']=='teacher_review_required' for row in result['rows']))
  self.assertEqual(result['generationStats']['providerCalls'],len(seen))
  self.assertEqual(result['generationStats']['sections'],6)
  self.assertTrue(result['generationStats']['coverage']['coveredPages']>=1)
 def test_one_question_retry_is_bound_to_source_and_excludes_previous(self):
  seen=[]
  def fake_generate(_tid,settings):
   seen.append(settings)
   return {'rows':[sample(17,3)],'count':1,'proposedCount':1,'discardedCount':0}
  with (patch.object(pro,'require_book',return_value=BOOK),
        patch.object(pro,'selected_ai_source',return_value=('text',PAGES[:8])),
        patch.dict(os.environ,{'GEMINI_API_KEY':'mock-key'}),
        patch.object(pro,'ai_generate',side_effect=fake_generate)):
   out=pro.ai_generate_v2('t',{'bookId':BOOK['id'],'consent':True,
       'startPage':1,'endPage':8,'count':12,'retryPage':3,
       'retryQuestion':'ما معنى أحد المصطلحات السابقة؟'})
  self.assertEqual(len(seen),1)
  self.assertEqual(seen[0]['startPage'],3)
  self.assertEqual(seen[0]['endPage'],3)
  self.assertIn('ما معنى أحد المصطلحات السابقة؟',seen[0]['excludeQuestions'])
  self.assertEqual(out['count'],1)
  self.assertEqual(out['rows'][0]['sourcePage'],3)
 def test_consent_and_provider_checks_happen_before_generation(self):
  with (patch.object(pro,'require_book',return_value=BOOK),
        patch.dict(os.environ,{'GEMINI_API_KEY':'mock-key'}),
        patch.object(pro,'ai_generate') as mock):
   with self.assertRaisesRegex(ValueError,'ai_consent_required'):
    pro.ai_generate_v2('t',{'bookId':BOOK['id'],'consent':False})
   mock.assert_not_called()
  with (patch.object(pro,'require_book',return_value=BOOK),
        patch.dict(os.environ,{'GEMINI_API_KEY':''}),
        patch.object(pro,'ai_generate') as mock):
   with self.assertRaisesRegex(ValueError,'ai_not_configured'):
    pro.ai_generate_v2('t',{'bookId':BOOK['id'],'consent':True})
   mock.assert_not_called()
 def test_pdf_layout_keeps_rotated_words_and_accepts_complete_columns(self):
  base='الادخار وسيلة للحفاظ على المال للمستقبل. يشمل الدرس أنشطة تطبيقية وتمارين وملاحظات مهمة عن التوفير.'
  complete='  '+base+'\n'
  missing='الادخار وسيلة للحفاظ على المال للمستقبل. يشمل الدرس أنشطة تطبيقية وتمارين وملاحظات.'
  self.assertTrue(pro.pdf_layout_is_complete(base,complete))
  self.assertFalse(pro.pdf_layout_is_complete(base,missing))
 def test_source_quote_rejection_reasons_and_safe_arabic_spelling(self):
  from game_lab_ai_quality import verify_ai_rows
  page=[{'p':3,'text':'الإدخار هو الاحتفاظ بجزء من الدخل لاستخدامه في المستقبل. الأسئلة تساعد الطلاب.'}]
  example={'q':'ما المقصود بالادخار حسب تعريف الدرس؟',
           'a':'الاحتفاظ بجزء من الدخل','sourcePage':3,
           'sourceQuote':'الادخار هو الاحتفاظ بجزء من الدخل لاستخدامه في المستقبل',
           'g':'الادخار','questionType':'mcq','choices':[
             'الاحتفاظ بجزء من الدخل','إنفاق كامل الدخل','الاقتراض دون خطة','إهمال المصروفات']}
  invalid_citation={**example,'q':'ما الذي يحدث عند إنفاق المال دون خطة؟',
                    'sourceQuote':'يمكن الادخار من خلال شراء السلع فقط دون تخطيط'}
  invalid_choice={**example,'choices':['نفس الإجابة','نفس الإجابة','نفس الإجابة','نفس الإجابة']}
  rows,reasons=verify_ai_rows([invalid_citation,invalid_choice,example],page,5,return_reasons=True)
  self.assertEqual(len(rows),1,rows)
  self.assertEqual(reasons.get('source_quote_mismatch'),1)
  self.assertEqual(reasons.get('invalid_choices'),1)
  self.assertEqual(rows[0]['sourcePage'],3)
 def test_zero_valid_questions_distinguishes_rejection_from_weak_text(self):
  def fake_generate(_tid,settings):
   return {'rows':[],'proposedCount':6,'discardedCount':6,
           'rejectionReasons':{'source_quote_mismatch':6}}
  with (patch.object(pro,'require_book',return_value=BOOK),
        patch.object(pro,'selected_ai_source',return_value=('text',PAGES[:3])),
        patch.dict(os.environ,{'GEMINI_API_KEY':'mock-key'}),
        patch.object(pro,'ai_generate',side_effect=fake_generate)):
   result=pro.ai_generate_v2('teacher1',{'bookId':BOOK['id'],
       'startPage':1,'endPage':3,'count':12,'consent':True})
  self.assertEqual(result['count'],0)
  self.assertIn('تعذر إثبات الاقتباسات',result['warning'])
  self.assertIn('source_quote_mismatch',result['generationStats']['rejectionReasons'])
  self.assertGreater(result['generationStats']['proposed'],0)
 def test_server_evidence_ids_resolve_original_quotes_and_wrong_id_is_rejected(self):
  from game_lab_ai_quality import source_evidence_bank,verify_ai_rows
  page={'p':9,'text':(
   'الادخار هو الاحتفاظ بجزء من الدخل لاستخدامه في المستقبل. '
   'الميزانية تساعد الأسرة على تخطيط المصروفات اليومية واختيار الأولويات. '
   'يساعد الادخار على الاستعداد للطوارئ والتخطيط للأهداف المستقبلية.')}
  prompt,bank=source_evidence_bank([page])
  self.assertIn('P9-E1 | صفحة 9 |',prompt)
  self.assertIn('P9-E1',bank)
  sample={'q':'ما المقصود بالادخار في الحياة اليومية؟',
          'a':'الاحتفاظ بجزء من الدخل', 'g':'التخطيط المالي',
          'sourcePage':9,'sourceEvidenceId':'P9-E1',
          'sourceQuote':'هذا اقتباس مختلف اخترعه نموذج التوليد',
          'questionType':'mcq','choices':[
             'استهلاك كامل المال','شراء أشياء غير ضرورية',
             'الاحتفاظ بجزء من الدخل','الاقتراض دون حاجة']}
  rows,reasons=verify_ai_rows([sample],[page],4,return_reasons=True,evidence_bank=bank)
  self.assertEqual(len(rows),1,(rows,reasons))
  self.assertEqual(rows[0]['sourceQuote'],bank['P9-E1']['quote'])
  self.assertEqual(rows[0]['sourceEvidenceId'],'P9-E1')
  self.assertIn('الادخار هو الاحتفاظ',rows[0]['sourceQuote'])
  self.assertNotIn('اقتباس مختلف',rows[0]['sourceQuote'])
  invalid={**sample,'sourceEvidenceId':'P9-E999'}
  rows,reasons=verify_ai_rows([invalid],[page],4,return_reasons=True,evidence_bank=bank)
  self.assertEqual(rows,[])
  self.assertEqual(reasons.get('invalid_evidence_id'),1)
  wrong_page={**sample,'sourcePage':10}
  rows,reasons=verify_ai_rows([wrong_page],[page],4,return_reasons=True,evidence_bank=bank)
  self.assertEqual(rows,[])
  self.assertEqual(reasons.get('invalid_source_page'),1)
  unrelated={**sample,'q':'كم وزن المريخ بالنسبة لزحل؟',
            'a':'الكواكب البعيدة'}
  rows,reasons=verify_ai_rows([unrelated],[page],4,return_reasons=True,evidence_bank=bank)
  self.assertEqual(rows,[])
  self.assertEqual(reasons.get('evidence_unrelated'),1)
 def test_actual_gemini_request_uses_only_bank_ids_and_recovers_quote(self):
  import io,json
  pro.init()  # Create isolated AI usage table; no production database or provider.
  from unittest.mock import patch
  page={'p':1,'text':(
   'وحدة المعالجة المركزية تنفذ التعليمات وتعالج البيانات داخل الحاسوب. '
   'وتقوم الذاكرة بتخزين البيانات مؤقتا أثناء عمل الجهاز. '
   'وتتصل الأجهزة الأخرى بالحاسوب بواسطة منافذ مختلفة.')}
  book={**BOOK,'page_count':1,'page_data':json.dumps([page],ensure_ascii=False)}
  seen=[]
  def fake_urlopen(request,timeout):
   payload=json.loads(request.data)
   prompt=payload['contents'][0]['parts'][0]['text']
   seen.append(prompt)
   schema=payload['generationConfig']['responseSchema']
   self.assertIn('sourceEvidenceId',schema['properties']['rows']['items']['required'])
   self.assertNotIn('sourceQuote',schema['properties']['rows']['items']['required'])
   self.assertIn('P1-E1',prompt)
   response={'rows':[{'q':'ما وظيفة وحدة المعالجة المركزية في الحاسوب؟',
        'a':'تنفذ التعليمات','g':'الأجهزة','sourcePage':1,
        'sourceEvidenceId':'P1-E1','questionType':'mcq',
        'difficulty':'easy','choices':['تنفذ التعليمات','تطبع الأوراق',
             'تطفئ الشاشة','تغير ألوان الطابعة'],'explanation':'وردت وظيفة المعالج في النص'}]}
   answer={'candidates':[{'content':{'parts':[{'text':json.dumps(response,ensure_ascii=False)}]}}]}
   return io.BytesIO(json.dumps(answer,ensure_ascii=False).encode('utf-8'))
  with (patch.object(pro,'require_book',return_value=book),
        patch.dict(os.environ,{'GEMINI_API_KEY':'test-placeholder-not-a-real-key'}),
        patch.object(pro.urllib.request,'urlopen',side_effect=fake_urlopen)):
   result=pro.ai_generate('teacher-fake-evidence',{'bookId':book['id'],
        'startPage':1,'endPage':1,'consent':True,'count':4,
        'grade':'السابع','subject':'المهارات الرقمية'})
  self.assertTrue(seen)
  self.assertEqual(result['count'],1,result)
  self.assertIn('تنفذ التعليمات',result['rows'][0]['sourceQuote'])
  self.assertEqual(result['rows'][0]['sourceEvidenceId'],'P1-E1')
 def test_browser_contract_and_pwa_cache_versions(self):
  html=Path('studio.html').read_text(encoding='utf-8')
  script=Path('tag-studio-book-ai-v1.js').read_text(encoding='utf-8')
  server=Path('game_lab_pro.py').read_text(encoding='utf-8')
  self.assertIn('id="tagBookQuestionMix"',html)
  self.assertIn('id="tagBookEngineStats"',html)
  self.assertIn('studio-auth.js?v=13.8',html)
  self.assertIn('/api/game-lab/pro/books/ai/retry',server)
  self.assertIn('ai_generate_v2(tid,data)',server)
  self.assertIn('tag-book-retry',script)
  self.assertIn('generationStats',script)
  self.assertIn('tagBookQuestionMix',script)
  self.assertNotIn('/api/room/start',script)

if __name__=='__main__':unittest.main()
