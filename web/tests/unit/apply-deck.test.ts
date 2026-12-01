import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fieldSummary, sourceLabel, type Field } from '../../app/apply/state';
import { timeline } from '../../app/tracker/timeline';

test('required alternatives count once when satisfied and whitespace stays blank', () => {
  const resume:Field = {id:'resume',type:'file',label:'Resume',required:true,alternative_group:'cv',options:[]};
  const text = {...resume,id:'paste',type:'textarea'};
  const city = {...text,id:'city',alternative_group:''};
  const result = fieldSummary([resume,text,city], {resume:'base',paste:null,city:' '});
  assert.equal(result.total,3); assert.equal(result.filled,1); assert.deepEqual(result.missing,[city]);
  assert.equal(sourceLabel({value:'test',source:'answer memory',reason:'',needs_review:false}), 'Answer memory');
});
test('timeline orders days and tracks real submissions separately', () => {
  const series = timeline([{date:'2026-06-08',submitted:1,dry_run_filled:3},{date:'2026-06-01',submitted:0,dry_run_filled:2}]);
  assert.deepEqual(series.map(s => [s.dry,s.sent]),[[2,0],[5,1]]);
});
test('template proof and deferred profile answers show their source and review state', () => {
  assert.equal(sourceLabel({value:'cover_letter',source:'letter template',reason:'',needs_review:false}), 'Letter template');
  assert.equal(sourceLabel({value:'0',source:'standard answer',reason:'',needs_review:false}), 'Standard answer');
  assert.equal(sourceLabel({value:null,source:'standard answer',reason:'Needs your answer',needs_review:true}), 'Needs you');
});
