package app.cimbarrecv;

import android.Manifest;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentValues;
import android.content.Intent;
import android.content.res.Configuration;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Bundle;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.util.Size;
import android.view.Gravity;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;

import androidx.activity.ComponentActivity;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.camera.core.ImageAnalysis;
import androidx.camera.core.ImageProxy;
import androidx.camera.core.Preview;
import androidx.camera.core.resolutionselector.AspectRatioStrategy;
import androidx.camera.core.resolutionselector.ResolutionSelector;
import androidx.camera.core.resolutionselector.ResolutionStrategy;
import androidx.camera.lifecycle.ProcessCameraProvider;
import androidx.camera.view.PreviewView;

import com.google.common.util.concurrent.ListenableFuture;

import java.io.File;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.IntConsumer;

public class MainActivity extends ComponentActivity {
    static {
        System.loadLibrary("cimbarrecv");
    }

    private static native byte[] decode(ByteBuffer rgba, int width, int height, int stride, int rotation,
                                        String dir, int[] status);

    private static native void reset();

    private static final String TEXT_NAME = "cimbar-text.txt";  // cimbarsend.py의 '텍스트 보내기'
    private static final int MAX_TEXT = 100_000;  // 바이트. 더 길면 클립보드 한도에 걸리므로 파일로 저장
    private static final String GUIDE = "PC 화면의 코드를 화면 가득 비추세요 (QR이 여러 개면 늘어선 방향으로 폰을 길게). 10cm보다 가까이 대지 마세요";
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final int[] status = new int[3];  // 진행률 %, 해독한 QR 수, 읽은 바이트
    private boolean saved;  // worker 스레드에서만 만진다
    private PreviewView view;
    private ProgressBar bar;
    private TextView text;
    private AutoCamera auto;  // UI 스레드에서만 만진다
    private float zoom = 2;  // 작은 화면을 가까이서 찍으므로 2배에서 시작. 슬라이더로 바꾼다
    private CheckBox bloom;  // 빛번짐 자동
    private SeekBar exposure;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        // 기본값(FILL_CENTER)으로 남는 공간을 꽉 채운다. 화면은 해독 영상의 일부라 보이는 것은 모두 해독에 들어간다
        view = new PreviewView(this);
        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        text = new TextView(this);
        text.setTextSize(16);
        text.setPadding(32, 16, 32, 16);
        Button again = new Button(this);
        again.setText("다시 받기");
        again.setOnClickListener(v -> {
            if (auto != null) auto.restart();
            worker.execute(() -> {
                reset();
                saved = false;
                show(0, GUIDE);
            });
        });
        LinearLayout controls = new LinearLayout(this);
        controls.setOrientation(LinearLayout.VERTICAL);
        controls.addView(bar, new LinearLayout.LayoutParams(-1, -2));
        controls.addView(text);
        // 배율 0.6~3.0 (0.1 단위)
        SeekBar magnify = slider("카메라 배율", progress -> {
            zoom = (6 + progress) / 10f;
            if (auto != null) auto.setZoom(zoom);
        });
        magnify.setMax(24);
        magnify.setProgress(Math.round(zoom * 10) - 6);
        TextView caption = new TextView(this);
        caption.setText("배율");
        caption.setPadding(32, 0, 0, 0);
        controls.addView(row(caption, magnify));
        // 왼쪽이 어둡다. 손대면 수동이 되고, 체크하면 다시 자동이 된다
        bloom = new CheckBox(this);
        bloom.setText("빛번짐 자동");
        bloom.setChecked(true);
        bloom.setOnCheckedChangeListener((button, checked) -> {
            if (auto != null) auto.setAuto(checked);
        });
        exposure = slider("빛번짐 조절", progress -> {
            if (auto == null) return;
            auto.setLevel(progress);
            bloom.setChecked(false);
        });
        controls.addView(row(bloom, exposure));
        Button send = new Button(this);
        send.setText("파일 보내기");
        send.setOnClickListener(v -> startActivity(new Intent(this, SendActivity.class)));
        LinearLayout buttons = new LinearLayout(this);
        buttons.addView(again, new LinearLayout.LayoutParams(0, -2, 1));
        buttons.addView(send, new LinearLayout.LayoutParams(0, -2, 1));
        controls.addView(buttons);
        root.addView(view);
        root.addView(controls);
        arrange(root);
        setContentView(root);
        show(0, GUIDE);

        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            startCamera();
        } else {
            registerForActivityResult(new ActivityResultContracts.RequestPermission(), granted -> {
                if (granted) startCamera();
                else text.setText("카메라 권한이 필요합니다");
            }).launch(Manifest.permission.CAMERA);
        }
    }

    /** 사용자가 움직일 때만 알려 주는 슬라이더. */
    private SeekBar slider(String description, IntConsumer onUser) {
        SeekBar bar = new SeekBar(this);
        bar.setContentDescription(description);
        bar.setPadding(48, 24, 48, 24);
        bar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar seekBar, int progress, boolean fromUser) {
                if (fromUser) onUser.accept(progress);
            }

            @Override
            public void onStartTrackingTouch(SeekBar seekBar) {
            }

            @Override
            public void onStopTrackingTouch(SeekBar seekBar) {
            }
        });
        return bar;
    }

    private LinearLayout row(TextView label, SeekBar bar) {
        LinearLayout row = new LinearLayout(this);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.addView(label, new LinearLayout.LayoutParams(Math.round(120 * getResources().getDisplayMetrics().density), -2));
        row.addView(bar, new LinearLayout.LayoutParams(0, -2, 1));
        return row;
    }

    /** 가로로 들면 버튼을 옆에 두어 미리보기를 크게 유지한다. */
    private void arrange(LinearLayout root) {
        boolean wide = getResources().getConfiguration().orientation == Configuration.ORIENTATION_LANDSCAPE;
        int panel = Math.round(220 * getResources().getDisplayMetrics().density);
        root.setOrientation(wide ? LinearLayout.HORIZONTAL : LinearLayout.VERTICAL);
        root.getChildAt(0).setLayoutParams(wide
                ? new LinearLayout.LayoutParams(0, -1, 1) : new LinearLayout.LayoutParams(-1, 0, 1));
        root.getChildAt(1).setLayoutParams(wide
                ? new LinearLayout.LayoutParams(panel, -1) : new LinearLayout.LayoutParams(-1, -2));
    }

    @Override
    public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        arrange((LinearLayout) view.getParent());
    }

    private void startCamera() {
        ListenableFuture<ProcessCameraProvider> future = ProcessCameraProvider.getInstance(this);
        future.addListener(() -> {
            try {
                // 미리보기와 해독 영상의 비율이 다르면 화면에 보이는 모서리 표식이 해독 영상에서 잘린다. 둘 다 4:3
                Preview preview = new Preview.Builder()
                        .setResolutionSelector(new ResolutionSelector.Builder()
                                .setAspectRatioStrategy(AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY)
                                .build())
                        .build();
                preview.setSurfaceProvider(view.getSurfaceProvider());
                // 칸이 뭉개지지 않게 분석 해상도는 1920x1440
                ImageAnalysis analysis = new ImageAnalysis.Builder()
                        .setResolutionSelector(new ResolutionSelector.Builder()
                                .setAspectRatioStrategy(AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY)
                                .setResolutionStrategy(new ResolutionStrategy(new Size(1920, 1440),
                                        ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER))
                                .build())
                        .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                        .build();
                analysis.setAnalyzer(worker, this::analyze);
                auto = new AutoCamera(this, future.get(), view, zoom, preview, analysis);
                exposure.setMax(auto.levels() - 1);
                exposure.setProgress(auto.level());
                if (!bloom.isChecked()) auto.setAuto(false);
            } catch (ExecutionException | InterruptedException | RuntimeException e) {
                text.setText("카메라를 열 수 없습니다: " + e.getMessage());
            }
        }, getMainExecutor());
    }

    private void analyze(ImageProxy image) {
        try (image) {
            if (saved) return;
            ImageProxy.PlaneProxy plane = image.getPlanes()[0];
            byte[] done = decode(plane.getBuffer(), image.getWidth(), image.getHeight(), plane.getRowStride(),
                    image.getImageInfo().getRotationDegrees(), getCacheDir().getPath(), status);
            if (done != null) {
                save(new String(done, StandardCharsets.UTF_8));
                return;
            }
            int percent = status[0], found = status[1], bytes = status[2];
            runOnUiThread(() -> {
                auto.update(SystemClock.elapsedRealtime(), bytes);
                if (bloom.isChecked()) exposure.setProgress(auto.level());
                bar.setProgress(percent);
                text.setText((found > 0 ? "받는 중 " + percent + "%  (해독한 QR " + found + ")" : GUIDE)
                        + "\n" + auto.label());
            });
        } catch (IOException | RuntimeException e) {
            show(0, "오류: " + e.getMessage());
        }
    }

    /** 캐시에 복원된 파일을 다운로드 폴더로 옮긴다. MediaStore라 저장소 권한이 필요 없다. */
    private void save(String name) throws IOException {
        File source = new File(getCacheDir(), name);
        if (name.equals(TEXT_NAME) && source.length() <= MAX_TEXT) {
            String body = new String(Files.readAllBytes(source.toPath()), StandardCharsets.UTF_8);
            source.delete();
            saved = true;
            show(100, "텍스트를 받았습니다");
            runOnUiThread(() -> showText(body));
            return;
        }
        ContentValues values = new ContentValues();
        values.put(MediaStore.Downloads.DISPLAY_NAME, name);
        Uri uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
        if (uri == null) throw new IOException("저장 위치를 만들 수 없습니다");
        long size = source.length();
        try (OutputStream out = getContentResolver().openOutputStream(uri)) {
            Files.copy(source.toPath(), out);
        }
        source.delete();
        saved = true;
        show(100, "완료: Download/" + name + " (" + size + " bytes)");
    }

    private void showText(String body) {
        TextView content = new TextView(this);
        content.setText(body);
        content.setTextIsSelectable(true);
        content.setPadding(48, 32, 48, 32);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(content);
        ClipboardManager clipboard = getSystemService(ClipboardManager.class);
        ClipData clip = ClipData.newPlainText("cimbar", body);
        clipboard.setPrimaryClip(clip);  // 받자마자 담아 둔다
        new AlertDialog.Builder(this)
                .setTitle("받은 텍스트 (클립보드에 복사됨)")
                .setView(scroll)
                .setPositiveButton("다시 복사", (dialog, which) -> clipboard.setPrimaryClip(clip))
                .setNegativeButton("닫기", null)
                .setCancelable(false)  // 바깥을 잘못 눌러 사라지지 않게
                .show();
    }

    private void show(int percent, String message) {
        runOnUiThread(() -> {
            bar.setProgress(percent);
            text.setText(message);
        });
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        worker.execute(MainActivity::reset);
        worker.shutdown();
    }
}
