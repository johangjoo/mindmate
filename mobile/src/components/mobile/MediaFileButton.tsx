import { useEffect, useId, useRef, useState } from 'react';
import { FileAudio, Images } from 'lucide-react';
import './MediaFileButton.css';

type Props = {
  kind: 'photo' | 'audio';
  file: File | null;
  disabled: boolean;
  onSelect: (file: File) => void;
};

export function MediaFileButton({ kind, file, disabled, onSelect }: Props) {
  const input = useRef<HTMLInputElement>(null);
  const filenameId = useId();
  const photo = kind === 'photo';
  const Icon = photo ? Images : FileAudio;
  const [thumbnail, setThumbnail] = useState('');
  useEffect(() => {
    if (!photo || !file) { setThumbnail(''); return; }
    const url = URL.createObjectURL(file);
    setThumbnail(url);
    return () => URL.revokeObjectURL(url);
  }, [photo, file]);
  return <div className="media-file">
    <input ref={input} type="file" hidden disabled={disabled}
      aria-label={photo ? '캐릭터 사진' : '음성 파일'}
      accept={photo ? 'image/jpeg,image/png,image/webp' : '.wav,.webm,.mp3,.m4a,audio/mp4'}
      onChange={event => {
        const selected = event.currentTarget.files?.[0];
        if (!selected) return;
        // Keep the File in the parent. The picker can then return the same file again.
        event.currentTarget.value = '';
        onSelect(selected);
      }}/>
    <button type="button" className="wide" disabled={disabled} onClick={() => input.current?.click()}
      aria-describedby={file ? filenameId : undefined}>
      <Icon size={19} aria-hidden="true"/>{photo ? '갤러리에서 선택' : '음성 파일 선택'}
    </button>
    {file && <div className="media-choice" role="status">
      {photo && thumbnail && <img src={thumbnail} alt="선택한 캐릭터 사진" width={64} height={64}
        decoding="async" onError={() => setThumbnail('')}/>}
      <span className="small muted" id={filenameId} title={file.name}>{file.name}</span>
    </div>}
  </div>;
}
