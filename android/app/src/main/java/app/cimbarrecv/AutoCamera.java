package app.cimbarrecv;

import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CaptureRequest;
import android.util.Range;
import android.view.MotionEvent;

import androidx.activity.ComponentActivity;
import androidx.annotation.OptIn;
import androidx.camera.camera2.interop.Camera2CameraControl;
import androidx.camera.camera2.interop.Camera2CameraInfo;
import androidx.camera.camera2.interop.CaptureRequestOptions;
import androidx.camera.camera2.interop.ExperimentalCamera2Interop;
import androidx.camera.core.Camera;
import androidx.camera.core.CameraInfo;
import androidx.camera.core.CameraSelector;
import androidx.camera.core.CameraState;
import androidx.camera.core.ExposureState;
import androidx.camera.core.FocusMeteringAction;
import androidx.camera.core.UseCase;
import androidx.camera.core.ZoomState;
import androidx.camera.lifecycle.ProcessCameraProvider;
import androidx.camera.view.PreviewView;
import androidx.lifecycle.Observer;

import java.util.Locale;

/**
 * 카메라의 배율, 노출(빛번짐), 터치 초점. 배율은 사용자가 정한다.
 * 노출은 자동이면 코드가 안 읽히는 동안 바꿔 가며 찾고, 수동이면 사용자가 고른 값을 쓴다. UI 스레드에서만 부른다.
 */
@OptIn(markerClass = ExperimentalCamera2Interop.class)
final class AutoCamera {

    /** 자동 노출 단계를 언제 넘길지만 정한다. */
    static final class Steps {
        static final long WAIT_MS = 2000;
        private final int count;
        int index;
        private long since, last, bytes;

        Steps(int count) {
            this.count = count;
        }

        /** bytes: 지금까지 읽은 바이트(누적). 다음 단계로 넘어가야 하면 true. */
        boolean update(long now, long bytes) {
            boolean read = bytes > this.bytes;
            this.bytes = bytes;
            // 읽히는 동안에는 그대로 둔다. 한참 안 불렸으면(화면을 벗어났으면) 처음부터 잰다
            if (read || now - last > WAIT_MS) since = now;
            last = now;
            if (now - since < WAIT_MS) return false;
            index = (index + 1) % count;
            since = now;
            return true;
        }

        /** 다음 update부터 다시 잰다. */
        void hold() {
            last = 0;
        }

        void restart() {
            index = 0;
            hold();
        }
    }

    // 수동 노출 단계 {셔터 1/n초, ISO}, 어두운 것부터. S24에서 시험해 조정할 값
    private static final int[][] MANUAL = {{500, 25}, {250, 25}, {120, 25}, {120, 35}, {120, 50}, {120, 70},
            {120, 100}, {120, 140}, {120, 200}, {120, 280}, {120, 400}, {120, 560}, {120, 800}};
    private static final float[] COMPENSATION = {-2, -1.5f, -1, -0.5f, 0, 0.5f, 1};  // 수동 노출이 없는 폰의 EV
    // 자동일 때 도는 순서 (위 단계의 위치). -1은 카메라 자동 노출 -1EV. 점점 어둡게 하고 마지막은 어두운 화면용
    private static final int[] AUTO_MANUAL = {-1, 8, 6, 4, 10};
    private static final int[] AUTO_COMPENSATION = {2, 0, 4};

    private final ComponentActivity owner;
    private final ProcessCameraProvider provider;
    private final PreviewView view;
    private final UseCase[] useCases;
    private final boolean manual;
    private final Steps steps;
    private final float mainMinZoom;
    private CameraInfo wide;  // 0.6배 초광각. 없으면 null
    private Camera camera;
    private boolean onWide, auto = true;
    private float zoom;
    private int level;  // 노출 단계의 위치
    private final Observer<CameraState> onState = this::reapply;

    AutoCamera(ComponentActivity owner, ProcessCameraProvider provider, PreviewView view, float zoom,
               UseCase... useCases) {
        this.owner = owner;
        this.provider = provider;
        this.view = view;
        this.useCases = useCases;
        this.zoom = zoom;
        bind(CameraSelector.DEFAULT_BACK_CAMERA);
        ZoomState state = camera.getCameraInfo().getZoomState().getValue();
        mainMinZoom = state == null ? 1 : state.getMinZoomRatio();
        for (CameraInfo info : provider.getAvailableCameraInfos()) {
            if (info.getLensFacing() == CameraSelector.LENS_FACING_BACK && info.getIntrinsicZoomRatio() < 0.95f) {
                wide = info;
            }
        }
        boolean supported = false;
        int[] capabilities = info(CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES);
        for (int capability : capabilities == null ? new int[0] : capabilities) {
            supported |= capability == CameraCharacteristics.REQUEST_AVAILABLE_CAPABILITIES_MANUAL_SENSOR;
        }
        manual = supported;
        level = manual ? 8 : 2;
        steps = new Steps(plan().length);
        setZoom(zoom);
        applyExposure();
        view.setOnTouchListener((v, event) -> {
            if (event.getAction() == MotionEvent.ACTION_UP) focus(event.getX(), event.getY());
            return true;
        });
    }

    void update(long now, long bytes) {
        if (auto && steps.update(now, bytes)) applyExposure();
    }

    void setZoom(float zoom) {
        this.zoom = zoom;
        steps.hold();  // 배율을 만지는 동안에는 노출을 바꾸지 않는다
        // 기본 카메라가 1배 아래를 못 내면 초광각 카메라로 바꿔 연다
        boolean needWide = wide != null && zoom < Math.min(mainMinZoom, 1);
        if (needWide != onWide) {
            try {
                bind(needWide ? wide.getCameraSelector() : CameraSelector.DEFAULT_BACK_CAMERA);
                onWide = needWide;
            } catch (IllegalArgumentException | IllegalStateException e) {
                wide = null;
                bind(CameraSelector.DEFAULT_BACK_CAMERA);
                onWide = false;
            }
        }
        applyZoom();
    }

    void setAuto(boolean auto) {
        this.auto = auto;
        steps.hold();
        applyExposure();
    }

    /** 사용자가 고른 값. 수동이 된다. */
    void setLevel(int level) {
        auto = false;
        this.level = level;
        applyExposure();
    }

    int level() {
        return level;
    }

    int levels() {
        return manual ? MANUAL.length : COMPENSATION.length;
    }

    void restart() {
        steps.restart();
        applyExposure();
    }

    /** 상태 줄에 보여줄 현재 설정. 어느 값에서 읽히는지 확인하는 데 쓴다. */
    String label() {
        int choice = auto ? plan()[steps.index] : level;
        String exposure = choice < 0 ? "-1EV"
                : manual ? "1/" + MANUAL[choice][0] + "초 ISO " + MANUAL[choice][1] : COMPENSATION[choice] + "EV";
        return String.format(Locale.US, "배율 %.1f× · %s %s", ratio() * intrinsic(), auto ? "자동" : "수동", exposure);
    }

    private int[] plan() {
        return manual ? AUTO_MANUAL : AUTO_COMPENSATION;
    }

    private void bind(CameraSelector selector) {
        if (camera != null) camera.getCameraInfo().getCameraState().removeObserver(onState);
        provider.unbindAll();
        camera = provider.bindToLifecycle(owner, selector, useCases);
        camera.getCameraInfo().getCameraState().observe(owner, onState);
    }

    /** 배율과 노출은 카메라가 닫히면 풀리므로 열릴 때마다 다시 넣는다. */
    private void reapply(CameraState state) {
        // 생성 중에 바로 불리면 건너뛴다 (생성자 끝에서 넣는다)
        if (state.getType() == CameraState.Type.OPEN && steps != null) {
            applyZoom();
            applyExposure();
        }
    }

    private float intrinsic() {
        return onWide ? wide.getIntrinsicZoomRatio() : 1;
    }

    /** 지금 카메라에 넣을 배율 (그 카메라가 낼 수 있는 범위로 자른다). */
    private float ratio() {
        ZoomState state = camera.getCameraInfo().getZoomState().getValue();
        float wanted = zoom / intrinsic();
        return state == null ? wanted : Math.max(state.getMinZoomRatio(), Math.min(wanted, state.getMaxZoomRatio()));
    }

    private void applyZoom() {
        camera.getCameraControl().setZoomRatio(ratio());
    }

    private void applyExposure() {
        int choice = auto ? plan()[steps.index] : level;
        if (auto && choice >= 0) level = choice;  // 슬라이더가 자동이 고른 값을 따라간다
        CaptureRequestOptions.Builder options = new CaptureRequestOptions.Builder();
        boolean fixed = manual && choice >= 0;
        if (fixed) {
            Range<Long> times = info(CameraCharacteristics.SENSOR_INFO_EXPOSURE_TIME_RANGE);
            Range<Integer> isos = info(CameraCharacteristics.SENSOR_INFO_SENSITIVITY_RANGE);
            long time = 1_000_000_000L / MANUAL[choice][0];
            int iso = MANUAL[choice][1];
            options.setCaptureRequestOption(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_OFF)
                    .setCaptureRequestOption(CaptureRequest.SENSOR_EXPOSURE_TIME, times == null ? time : times.clamp(time))
                    .setCaptureRequestOption(CaptureRequest.SENSOR_SENSITIVITY, isos == null ? iso : isos.clamp(iso))
                    .setCaptureRequestOption(CaptureRequest.SENSOR_FRAME_DURATION, 1_000_000_000L / 30);
        }
        // 빈 묶음을 넣으면 수동 설정이 풀리고 자동 노출로 돌아간다
        Camera2CameraControl.from(camera.getCameraControl()).setCaptureRequestOptions(options.build());
        ExposureState state = camera.getCameraInfo().getExposureState();
        if (!fixed && state.isExposureCompensationSupported()) {
            float ev = choice < 0 ? -1 : COMPENSATION[choice];
            int index = Math.round(ev / state.getExposureCompensationStep().floatValue());
            camera.getCameraControl().setExposureCompensationIndex(state.getExposureCompensationRange().clamp(index));
        }
    }

    private void focus(float x, float y) {
        camera.getCameraControl().startFocusAndMetering(new FocusMeteringAction.Builder(
                view.getMeteringPointFactory().createPoint(x, y), FocusMeteringAction.FLAG_AF).build());
    }

    private <T> T info(CameraCharacteristics.Key<T> key) {
        return Camera2CameraInfo.from(camera.getCameraInfo()).getCameraCharacteristic(key);
    }
}
