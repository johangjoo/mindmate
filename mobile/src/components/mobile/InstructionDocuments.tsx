import { useRef, useState, type ReactNode } from 'react';
import { FileText, Paperclip, X } from 'lucide-react';
import { RequestError } from '../../api';

type FileInfo = {name:string;pages?:number};
export type Attachments = {documents?:{name:string;data:string}[];use_memory?:boolean};
export type DocumentInfo = {documents?:FileInfo[];use_memory?:boolean};
const limit = 6 * 1024 * 1024;
const countLimit = 3;

export function documentError(error: RequestError) {
  switch (error.code) {
    case 'PDF_PAGE_LIMIT': return '첨부한 PDF의 전체 쪽수를 60쪽 이하로 줄여 주세요.';
    case 'PDF_TEXT_LIMIT': return '문서의 글자 수가 너무 많습니다. 필요한 부분만 추려서 다시 첨부하세요.';
    case 'PDF_PASSWORD': return '암호가 필요한 PDF입니다. 암호 없이 열리는 파일을 첨부하세요.';
    case 'PDF_NO_TEXT': return '문서에서 글자를 찾지 못했습니다. 문자 인식(OCR) 후 다시 첨부하세요.';
    case 'PDF_UNREADABLE': return 'PDF를 읽지 못했습니다. 파일을 PDF로 다시 저장한 뒤 첨부하세요.';
  }
  if (error.status === 413) return '첨부한 PDF의 합계가 6 MiB, 60쪽 이하인지 확인하세요.';
  if (error.status === 422) return '입력 내용과 첨부 파일을 확인하세요. 암호 없이 열리고 글자를 선택할 수 있는 PDF가 필요합니다.';
  return error.message;
}

function pdfProblem(file:File, files:File[]) {
  if (files.length >= countLimit) return 'PDF는 최대 3개까지 첨부할 수 있습니다.';
  if (files.reduce((n,f)=>n+f.size,file.size) > limit) return 'PDF 용량을 합계 6 MiB 이하로 줄여 주세요.';
  if (!file.size) return '빈 파일입니다. 다른 PDF를 선택하세요.';
  if (file.name.length > 120) return '확장자를 포함해 파일명을 120자 이하로 줄여 주세요.';
  if (!/\.pdf$/i.test(file.name) || !file.name.slice(0,-4).trim() || /[\\/:\x00-\x1f\x7f]/.test(file.name)
    || (file.type && !['application/pdf','application/octet-stream'].includes(file.type.toLowerCase()))) {
    return 'PDF 파일만 첨부할 수 있습니다.';
  }
  if (files.some(f=>f.name.normalize().toLowerCase() === file.name.normalize().toLowerCase())) {
    return '같은 이름의 파일이 있습니다. 교체하려면 먼저 목록에서 삭제하세요.';
  }
  return '';
}

// Read lazily. A picker grant can expire between selection and explicit submission.
function encodePdf(file:File): Promise<string> {
  return new Promise((resolve,reject) => {
    const reader = new FileReader();
    const unreadable = () => reject(new RequestError('‘'+file.name+'’ 파일을 읽을 수 없습니다. 삭제 후 다시 선택하세요.', 0));
    reader.onerror = reader.onabort = unreadable;
    reader.onload = () => {
      const data = String(reader.result).split(',')[1];
      if (!data || atob(data.slice(0,8)).slice(0,5) !== '%PDF-') return unreadable();
      resolve(data);
    };
    reader.readAsDataURL(file);
  });
}

export async function encodeDocuments(files:File[], useMemory:boolean):Promise<Attachments> {
  if (!files.length) return {};
  const documents = await Promise.all(files.map(async file=>({name:file.name,data:await encodePdf(file)})));
  return {documents,use_memory:useMemory};
}

function StoredFiles({files}:{files:FileInfo[]}) {
  return <>{files.map(file=><div key={file.name} className="instruction-file">
    <FileText size={16} aria-hidden="true"/><span>{file.name}</span>
    {file.pages !== undefined && <small>{file.pages}쪽</small>}
  </div>)}</>;
}

type Props = {
  files:File[]; change:(files:File[])=>void; useMemory:boolean; toggle:(value:boolean)=>void;
  stored?:FileInfo[]; removeStored?:()=>void; children?:ReactNode;
};
export function DocumentPicker({files, change, useMemory, toggle, stored, removeStored, children}:Props) {
  const picker = useRef<HTMLInputElement>(null);
  const [problem,setProblem] = useState('');
  const count = stored?.length || files.length;
  return <div className="instruction-documents">
    <input hidden type="file" aria-label="검색용 PDF" ref={picker} accept="application/pdf"
      onChange={e=>{
        const selected = e.currentTarget.files?.[0];
        e.currentTarget.value = '';
        if (!selected) return;
        const reason = pdfProblem(selected,files);
        setProblem(reason);
        if (!reason) change([...files,selected]);
      }}/>
    <div className="row between">
      <strong>검색용 문서 <span>{count ? count + ' / 3' : '(선택)'}</span></strong>
      <button type="button" onClick={()=>picker.current?.click()} disabled={files.length>=countLimit}
        aria-describedby="pdf-constraints">
        <Paperclip size={16} aria-hidden="true"/>PDF 첨부
      </button>
    </div>
    <p id="pdf-constraints" className="muted small">텍스트 PDF 최대 3개 · 합계 6 MiB, 60쪽 이하</p>
    {children}
    {!!stored?.length && <>
      <StoredFiles files={stored}/>
      <div className="row between">
        <span className="small muted">새 PDF를 첨부하면 전체 교체</span>
        <button type="button" onClick={()=>{setProblem(''); removeStored?.();}}>문서 제거</button>
      </div>
    </>}
    {problem && <p role="alert" className="error">{problem}</p>}
    {files.map(file=><div key={file.name} className="instruction-file">
      <FileText size={16} aria-hidden="true"/>
      <span>{file.name}</span>
      <button type="button" aria-label={file.name+' 제거'} onClick={()=>{
        setProblem('');
        if (files.length === 1) toggle(false);
        change(files.filter(f=>f!==file));
      }}><X size={18} aria-hidden="true"/></button>
    </div>)}
    {!!count && <>
      <label className="check"><input type="checkbox" checked={useMemory} onChange={e=>toggle(e.target.checked)}/>개인 기억 함께 사용</label>
      <p className="small muted">{useMemory ? '답변할 때 문서와 과거 기억을 참고합니다.' : '과거 기억은 불러오지 않습니다.'} 새 대화는 기존 설정대로 저장됩니다.</p>
    </>}
  </div>;
}

export function DocumentDetails({item}:{item:DocumentInfo}) {
  if (!item.documents?.length) return null;
  return <div className="instruction-documents">
    <strong>검색용 문서 {item.documents.length}개</strong>
    <span className="instruction-memory">개인 기억 {item.use_memory?'사용':'미사용'}</span>
    <StoredFiles files={item.documents}/>
    <p className="small muted">질문과 관련된 부분을 찾아 답변합니다. {item.use_memory ? '과거 기억도 참고합니다.' : '새 대화는 기존 설정대로 저장됩니다.'}</p>
  </div>;
}
