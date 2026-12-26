package app.cimbarrecv;

import android.content.res.Configuration;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.drawable.BitmapDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.provider.OpenableColumns;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import androidx.activity.ComponentActivity;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;

/** 파일을 골라 이 폰 화면에 cimbar 애니메이션으로 띄운다. 다른 폰이 MainActivity로 비춰 받는다. */
public class SendActivity extends ComponentActivity {
    static {
        System.loadLibrary("cimbarrecv");
    }

    private static native int open(byte[] data, byte[] name, int mode);

    private static native void frame(ByteBuffer rgba, int codes, boolean vertical);

    private static native void close();

    // 칸 크기별 규격과 화면 크기 (Sender.h, cimbarsend.py와 같다)
    private static final int[] MODES = {69, 66, 68};
    private static final int[][] SIZES = {{448, 394}, {736, 637}, {1024, 1024}};
    private static final String[] LABELS = {"큰 칸 (느림)", "중간 칸", "작은 칸 (빠름)"};
    private static final int MAX_CODES = 2;  // 한 화면에 나란히 놓는 cimbar QR 수
    private static final int FPS = 15;
    private static final int MAX_BYTES = 100 << 20;  // 원본 상한. 압축 후 상한(큰 칸 약 22MB, 나머지 32MB)은 네이티브에서 확인

    private final ScheduledExecutorService worker = Executors.newSingleThreadScheduledExecutor();
    private final BitmapDrawable[] screens = new BitmapDrawable[2];  // 그리는 중인 화면을 덮어쓰지 않게 번갈아 쓴다
    private volatile boolean visible;
    private String name;  // name, data, need, sent, job은 worker 스레드에서만 만진다
    private byte[] data;
    private int need, sent;
    private ByteBuffer pixels;  // worker 스레드에서만 만진다. codes, vertical도 send() 때의 값
    private int codes;
    private boolean vertical;
    private ScheduledFuture<?> job;
    private volatile int size;  // MODES의 위치. 처음은 폰 화면에서 잘 읽히는 큰 칸
    private volatile int count = 1;  // cimbar QR 수
    private volatile boolean portrait;  // 세로면 QR을 위아래로, 가로면 옆으로 놓는다 (받는 폰도 같은 방향으로)
    private ImageView view;
    private TextView text;
    private LinearLayout buttons;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        LinearLayout root = new LinearLayout(this);  // 상태 글자와 버튼은 QR을 가리지 않게 따로 둔다
        root.setBackgroundColor(Color.BLACK);
        text = new TextView(this);
        text.setTextColor(Color.WHITE);
        text.setPadding(48, 48, 16, 16);
        Button change = new Button(this);
        change.setText("크기: " + LABELS[size]);
        change.setOnClickListener(v -> {
            size = (size + 1) % MODES.length;
            change.setText("크기: " + LABELS[size]);
            restart();
        });
        Button more = new Button(this);
        more.setText("QR: " + count + "개");
        more.setOnClickListener(v -> {
            count = count % MAX_CODES + 1;
            more.setText("QR: " + count + "개");
            restart();
        });
        buttons = new LinearLayout(this);
        buttons.addView(change, new LinearLayout.LayoutParams(-2, -2));
        buttons.addView(more, new LinearLayout.LayoutParams(-2, -2));
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.addView(text);
        panel.addView(buttons);
        text.setText("보낼 파일을 고르세요");
        view = new ImageView(this);
        view.setPadding(16, 16, 16, 16);  // 코드 둘레 검은 여백
        view.setOnClickListener(v -> panel.setVisibility(  // QR을 터치하면 전체 화면, 다시 터치하면 해제
                panel.getVisibility() == View.GONE ? View.VISIBLE : View.GONE));
        root.addView(panel);
        root.addView(view);
        arrange(root);
        setContentView(root);

        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);  // 상태줄, 내비게이션 바를 숨겨 코드를 키운다
        WindowInsetsControllerCompat bars = WindowCompat.getInsetsController(getWindow(), root);
        bars.setSystemBarsBehavior(WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
        bars.hide(WindowInsetsCompat.Type.systemBars());

        registerForActivityResult(new ActivityResultContracts.OpenDocument(), uri -> {
            if (uri == null) finish();
            else start(uri);
        }).launch(new String[]{"*/*"});
    }

    private void arrange(LinearLayout root) {
        portrait = getResources().getConfiguration().orientation != Configuration.ORIENTATION_LANDSCAPE;
        root.setOrientation(portrait ? LinearLayout.VERTICAL : LinearLayout.HORIZONTAL);
        buttons.setOrientation(portrait ? LinearLayout.HORIZONTAL : LinearLayout.VERTICAL);
        int side = Math.round(150 * getResources().getDisplayMetrics().density);
        root.getChildAt(0).setLayoutParams(new LinearLayout.LayoutParams(portrait ? -1 : side, portrait ? -2 : -1));
        root.getChildAt(1).setLayoutParams(portrait
                ? new LinearLayout.LayoutParams(-1, 0, 1) : new LinearLayout.LayoutParams(0, -1, 1));
    }

    @Override
    public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        arrange((LinearLayout) view.getParent());
        restart();  // 같은 파일은 받는 쪽이 이어 받는다
    }

    private void start(Uri uri) {
        text.setText("압축 중...");
        worker.execute(() -> {
            try {
                name = displayName(uri);
                data = read(uri);
                send();
            } catch (IOException | RuntimeException | OutOfMemoryError e) {
                fail(e.getMessage());
            }
        });
    }

    private void restart() {
        worker.execute(() -> {
            try {
                if (data != null) send();
            } catch (RuntimeException | OutOfMemoryError e) {
                fail(e.getMessage());
            }
        });
    }

    /** 지금 고른 크기로 처음부터 보낸다. worker 스레드에서 부른다. */
    private void send() {
        if (job != null) job.cancel(false);
        codes = count;
        vertical = portrait;
        int width = vertical ? SIZES[size][0] : span(SIZES[size][0]);
        int height = vertical ? span(SIZES[size][1]) : SIZES[size][1];
        pixels = ByteBuffer.allocateDirect(width * height * 4);
        for (int i = 0; i < screens.length; i++) {
            screens[i] = new BitmapDrawable(getResources(),
                    Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888));
            screens[i].setFilterBitmap(false);  // 확대해도 칸 경계가 또렷하게
        }
        sent = 0;
        need = open(data, name.getBytes(StandardCharsets.UTF_8), MODES[size]);
        need = (need + codes - 1) / codes;  // 한 화면에 codes장이 들어간다
        if (need == 0) {
            fail("압축 후 크기가 너무 큽니다. 더 작은 칸을 고르세요");
            return;
        }
        job = worker.scheduleAtFixedRate(this::tick, 0, 1000 / FPS, TimeUnit.MILLISECONDS);
    }

    /** QR codes개와 그 사이 간격을 합친 길이. */
    private int span(int side) {
        return side * codes + side / 5 * (codes - 1);
    }

    private void fail(String reason) {
        runOnUiThread(() -> {
            ((View) text.getParent()).setVisibility(View.VISIBLE);  // 전체 화면이어도 이유는 보여 준다
            text.setText("보낼 수 없습니다: " + reason);
        });
    }

    private void tick() {
        if (!visible) return;
        pixels.rewind();
        frame(pixels, codes, vertical);
        BitmapDrawable screen = screens[sent % 2];
        screen.getBitmap().copyPixelsFromBuffer(pixels);
        float shake = new float[]{0, -4, 0, 4}[sent % 4];  // 살짝 흔들어 수신기가 새 화면을 구분하게 한다
        String status = "화면 " + (++sent) + " / 최소 " + need + "\n" + name + "\nQR을 터치하면 전체 화면";
        runOnUiThread(() -> {
            view.setImageDrawable(screen);
            view.setTranslationX(shake);
            view.setTranslationY(shake);
            text.setText(status);
        });
    }

    private String displayName(Uri uri) {
        try (Cursor cursor = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME},
                null, null, null)) {
            if (cursor != null && cursor.moveToFirst()) return cursor.getString(0);
        }
        return "file";
    }

    private byte[] read(Uri uri) throws IOException {
        try (InputStream in = getContentResolver().openInputStream(uri)) {
            if (in == null) throw new IOException("파일을 열 수 없습니다");
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[1 << 16];
            for (int n; (n = in.read(buffer)) > 0; ) {
                if (out.size() + n > MAX_BYTES) throw new IOException("100MB를 넘는 파일입니다");
                out.write(buffer, 0, n);
            }
            return out.toByteArray();
        }
    }

    @Override
    protected void onStart() {
        super.onStart();
        visible = true;
    }

    @Override
    protected void onStop() {
        super.onStop();
        visible = false;
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        worker.execute(SendActivity::close);
        worker.shutdown();  // 예약된 tick은 shutdown과 함께 취소된다
    }
}
