// Compile the phone client independently, preserving the desktop web server and dist.
import {build} from 'vite';
import {build as compile} from 'esbuild';
import {join, resolve} from 'node:path';
import {readFile, writeFile} from 'node:fs/promises';

const outDir=resolve(process.argv[2]);
const replacements = [
  ['API 키: 계정 인증용 · 브라우저 평문 저장 없음','연결한 계정은 이 휴대폰에 암호화해 저장됩니다.'],
  ['autoComplete="current-password"', 'autoComplete="off"'],
];
await build({
  plugins:[{ name:'mindmate-android',enforce:'pre',transform(code,id){
      if(!id.replaceAll('\\','/').endsWith('/src/App.tsx'))return;
      for(const [old,next] of replacements){
        if(!code.includes(old))throw new Error('Review the Android account form before packaging.');
        code=code.replace(old,next);
      }
      return code;
  }}],
  build:{outDir,emptyOutDir:false,sourcemap:false},
  envDir:false,
});
await compile({entryPoints:['android/web/native.ts'],format:'iife',bundle:true,minify:true,platform:'browser',target:'chrome100',outfile:join(outDir,'assets/native.js')});
const index=join(outDir,'index.html');
const html=await readFile(index,'utf8');
await writeFile(index,html.replace('<head>','<head>\n    <script src="/assets/native.js"></script>'));
