package org.simbox.offlineexpenses;
import android.app.Activity; import android.os.Bundle; import android.graphics.*; import android.view.*; import java.io.*; import java.nio.charset.StandardCharsets;
public final class Expenses extends Activity {
 public void onCreate(Bundle b){super.onCreate(b); setContentView(new View(this){ final Paint p=new Paint(1); String text=load(); String load(){try{InputStream i=getAssets().open("fixture.txt"); byte[] x=new byte[i.available()]; i.read(x); return new String(x,StandardCharsets.UTF_8);}catch(Exception e){return "fixture unavailable";}}
 protected void onDraw(Canvas c){c.drawColor(Color.WHITE);p.setColor(Color.rgb(25,35,55));p.setTextSize(44);c.drawText("Offline Expenses",40,80,p);p.setTextSize(28);int y=140;for(String line:text.split("\\n")){c.drawText(line,40,y,p);y+=42;}}}); }
}
