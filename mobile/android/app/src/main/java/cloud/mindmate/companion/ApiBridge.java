package cloud.mindmate.companion;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.IOException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import java.security.SecureRandom;
import java.util.Map;
import java.util.concurrent.*;
import java.util.function.Consumer;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;
import javax.net.ssl.HttpsURLConnection;

/** Only the bundled page's private message port may submit account-relative calls. */
final class ApiBridge implements Closeable {
    private static final String BASE=BuildEndpoint.ORIGIN + "/users/";
    private static final String ALIAS="mindmate.account.v1";
    private static final int MAX=12*1024*1024;
    private final SharedPreferences vault;
    private final ExecutorService io = new ThreadPoolExecutor(4,4,30,TimeUnit.SECONDS,
            new ArrayBlockingQueue<Runnable>(48));
    private final Map<Long,HttpsURLConnection> active=new ConcurrentHashMap<>();
    private final Object lock=new Object();
    private volatile boolean closed;
    private volatile Account current;
    private boolean loaded;
    private static final class Account {
        final String id,key,preview;
        Account(String id,String key){
            this.id=id; this.key=key;
            byte[] random=new byte[32];new SecureRandom().nextBytes(random);
            StringBuilder b=new StringBuilder();
            for(byte v:random)b.append(Integer.toHexString((v&255)+256).substring(1));
            preview=b.toString();
        }
    }
    ApiBridge(Context context){
        vault=context.getSharedPreferences("account", Context.MODE_PRIVATE);
    }
    private SecretKey vaultKey() throws Exception {
        KeyStore store=KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if(store.containsAlias(ALIAS))return (SecretKey)store.getKey(ALIAS,null);
        KeyGenerator generator=KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore");
        generator.init(new KeyGenParameterSpec.Builder(ALIAS,KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256).build());
        return generator.generateKey();
    }
    private static byte[] bytes(String s){return s.getBytes(StandardCharsets.UTF_8);}
    private static String encode(byte[] b){return Base64.encodeToString(b,Base64.NO_WRAP);}
    private static byte[] decode(String s){return Base64.decode(s,Base64.NO_WRAP);}
    private Account load(){
        synchronized(lock){
            if(loaded)return current;
            String record=vault.getString("credential",null);
            if(record!=null){
                try{
                    String[] fields=record.split("\\.");
                    Cipher c=Cipher.getInstance("AES/GCM/NoPadding");
                    c.init(Cipher.DECRYPT_MODE,vaultKey(),new GCMParameterSpec(128,decode(fields[0])));
                    JSONObject obj=new JSONObject(new String(c.doFinal(decode(fields[1])), StandardCharsets.UTF_8));
                    current=new Account(obj.getString("id"),obj.getString("key"));
                }catch(Exception e){ current=null; }
            }
            loaded=true;
            return current;
        }
    }
    private void store(Account a) throws Exception {
        SharedPreferences.Editor edit=vault.edit();
        if(a==null)edit.remove("credential");
        else{
            Cipher c=Cipher.getInstance("AES/GCM/NoPadding");
            c.init(Cipher.ENCRYPT_MODE,vaultKey());
            JSONObject obj=new JSONObject().put("id",a.id).put("key",a.key);
            edit.putString("credential",encode(c.getIV())+"."+encode(c.doFinal(bytes(obj.toString()))));
        }
        if(!edit.commit()) throw new IOException();
        current=a; loaded=true;
    }
    void handle(String json,Consumer<String> reply){
        if(closed || json==null || json.length()>MAX*4/3+32768)return;
        try{
            io.execute(()->{
                long id=-1;
                try{
                    JSONObject request=new JSONObject(json);
                    id=request.getLong("id");
                    if(id<0||closed)return;
                    if("cancel".equals(request.optString("kind"))){
                        HttpsURLConnection conn=active.get(id);
                        if(conn!=null)conn.disconnect();
                        return;
                    }
                    JSONObject result=execute(id,request);
                    if(!closed)reply.accept(result.put("id",id).toString());
                }catch(Exception e){
                    if(!closed&&id>=0)reply.accept("{\"id\":"+id+",\"status\":503}");
                }
            });
        } catch(RejectedExecutionException ignored) {
            // The web layer also bounds outstanding requests and applies a deadline.
        }
    }
    private static JSONObject status(int n)throws Exception{return new JSONObject().put("status",n);}
    private JSONObject execute(long id,JSONObject q)throws Exception{
        Account a=load();
        String op=q.getString("kind");
        if("auth".equals(op))return status(200).put("userId",a==null?"":a.id);
        if("logout".equals(op)){
            synchronized(lock){store(null);}
            return status(200);
        }
        if("login".equals(op)){
            String user=q.getString("userId"),key=q.getString("apiKey");
            if(!user.matches("[A-Za-z0-9_-]{1,128}")||!key.matches("[!-~]{1,512}"))return status(400);
            Account test=new Account(user,key);
            JSONObject response=send(id,test,"","GET",new JSONObject());
            if(response.getInt("status")!=200)return status(response.getInt("status"));
            JSONObject profile=new JSONObject(response.getString("text"));
            if(!user.equals(profile.optString("user_id")))return status(401);
            synchronized(lock){
                if(current!=a||closed)return status(409);
                store(test);
            }
            return status(200).put("userId",user).put("userName",profile.optString("user_name"));
        }
        if(!"request".equals(op))return status(400);
        if(a==null || !a.id.equals(q.optString("userId")))return status(401);
        String path=q.getString("path"),verb=q.getString("method");
        if(!ApiPaths.allowed(verb,path))return status(400);
        JSONObject res=send(id,a,path,verb,q);
        synchronized(lock){
            if(current!=a)return status(409);
            if(res.getInt("status")==401)store(null);
        }
        return res;
    }
    private JSONObject send(long id,Account a,String suffix,String method,JSONObject q)throws Exception{
        if(closed)return status(503);
        HttpsURLConnection c=(HttpsURLConnection)new URL(BASE+a.id+suffix).openConnection();
        active.put(id,c);
        try{
            c.setInstanceFollowRedirects(false);
            c.setUseCaches(false);
            c.setConnectTimeout(10000);
            c.setReadTimeout(suffix.endsWith("/extract")?900000:125000);
            c.setRequestMethod(method);
            c.setRequestProperty("User-Agent","MindMateMobile/1.0");
            c.setRequestProperty("X-API-Key",a.key);
            if(suffix.startsWith("/inference/tts/voices/"))
                c.setRequestProperty("X-Mindmate-Preview-Session",a.preview);
            boolean binary=q.optBoolean("binary");
            c.setRequestProperty("Accept",binary?(suffix.startsWith("/avatars/")?"image/png":"audio/wav"):"application/json");
            if(q.has("body")){
                if("GET".equals(method))return status(400);
                byte[] payload;
                String type="application/json";
                if(q.optBoolean("upload")){
                    type=q.getString("contentType");
                    if(!"POST".equals(method)||!((suffix.startsWith("/avatars?")&&type.matches("image/(png|jpeg|webp)"))
                            ||(suffix.startsWith("/voices?")&&"application/octet-stream".equals(type))))return status(400);
                    payload=decode(q.getString("body"));
                    if(payload.length>MAX)return status(413);
                    String tag=q.optString("idempotency");
                    if(!tag.isEmpty()){
                        if(!tag.matches("[A-Za-z0-9_-]{1,128}"))return status(400);
                        c.setRequestProperty("Idempotency-Key",tag);
                    }
                }else{
                    int limit=ApiPaths.maxJsonBytes(method,suffix);
                    String body=q.getString("body");
                    if(body.length()>limit)return status(413);
                    payload=bytes(body);
                    if(payload.length>limit)return status(413);
                }
                c.setRequestProperty("Content-Type",type);
                c.setDoOutput(true);
                c.setFixedLengthStreamingMode(payload.length);
                try(OutputStream out=c.getOutputStream()){out.write(payload);}
            }
            int code=c.getResponseCode();
            if(code<200||code>=300){
                String reason=c.getHeaderField("X-MindMate-PDF-Error");
                if(ApiPaths.pdfError(method,suffix,code,reason))return status(code).put("code",reason);
                return status(code);
            }
            if(code==204)return status(code);
            ByteArrayOutputStream content=new ByteArrayOutputStream();
            try(InputStream in=c.getInputStream()){
                byte[] buf=new byte[16384];
                for(int n;(n=in.read(buf))!=-1;){
                    if(content.size()+n>MAX)return status(413);
                    content.write(buf,0,n);
                }
            }
            if(!binary)return status(code).put("text",content.toString("UTF-8"));
            JSONObject headers=new JSONObject();
            for(String h:new String[]{"Content-Type","X-Voice-ID","X-Voice-Revision","X-TTS-Model"}){
                String v=c.getHeaderField(h); if(v!=null)headers.put(h,v);
            }
            headers.put("Content-Length",""+content.size());
            return status(code).put("data",encode(content.toByteArray())).put("headers",headers);
        }finally{active.remove(id);c.disconnect();}
    }
    public void close(){
        closed=true;
        io.shutdownNow();
        for(HttpsURLConnection connection:active.values())connection.disconnect();
    }
}
