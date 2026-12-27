// 받기: 카메라 프레임(RGBA)을 libcimbar 디코더에 넣고, 파일이 완성되면 이름을 돌려준다.
// 보내기: 파일을 cimbar 화면(RGBA)으로 만든다.
#include "MultiThreadedDecoder.h"
#include "Sender.h"

#include <jni.h>
#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>
#include <algorithm>
#include <memory>
#include <vector>

namespace {
	constexpr int MODES[] = {66, 69, 68};
	constexpr int COUNT = 3;
	constexpr int CODES = MultiThreadedDecoder::MAX_CODES;
	std::unique_ptr<MultiThreadedDecoder> decoders[COUNT];  // Java의 분석 스레드에서만 만진다
	int locked = -1;  // 데이터가 읽히는 규격. 정해지기 전에는 번갈아 시도한다
	int layout = 1;  // 고정된 규격에서 한 화면의 cimbar QR 수
	unsigned long yield = 0;  // 고정된 배치로 마지막에 얻은 바이트 수
	unsigned turn = 0, idle = 0;
	unsigned long seen[COUNT][CODES] = {};
	fountain_encoder_stream::ptr outgoing;  // Java의 송신 스레드에서만 만진다
	int outgoingMode = 0;

	std::string to_string(JNIEnv* env, jbyteArray bytes)
	{
		std::string out(env->GetArrayLength(bytes), '\0');
		env->GetByteArrayRegion(bytes, 0, out.size(), reinterpret_cast<jbyte*>(&out[0]));
		return out;
	}
}

extern "C" {

// 반환: 완성된 파일명(UTF-8 바이트) 또는 null. status[0]=진행률 %, status[1]=해독한 화면 수, status[2]=읽은 바이트
JNIEXPORT jbyteArray JNICALL
Java_app_cimbarrecv_MainActivity_decode(JNIEnv* env, jclass, jobject buffer, jint width, jint height,
                                        jint stride, jint rotation, jstring dir, jintArray status)
{
	if (!decoders[0])
	{
		const char* path = env->GetStringUTFChars(dir, nullptr);
		for (int i = 0; i < COUNT; ++i)
		{
			cimbar::Config::update(MODES[i]);
			decoders[i] = std::make_unique<MultiThreadedDecoder>(path, MODES[i]);
		}
		env->ReleaseStringUTFChars(dir, path);
	}

	cv::Mat rgba(height, width, CV_8UC4, env->GetDirectBufferAddress(buffer), stride);
	cv::Mat rgb;
	cv::cvtColor(rgba, rgb, cv::COLOR_RGBA2RGB);
	if (rotation)
		cv::rotate(rgb, rgb, rotation / 90 - 1);  // 90, 180, 270 -> cv::RotateFlags
	// 정해지기 전에는 규격 3 x QR 수 2를 돌아가며 시도한다. 고정돼도 가끔 다른 수로 읽어 본다
	// (여러 개짜리 화면의 일부만 읽혀 적은 수로, 또는 조각이 우연히 읽혀 틀린 수로 고정되는 경우)
	++turn;
	if (locked < 0)
		decoders[turn % COUNT]->add(rgb, 1 + turn / COUNT % CODES);
	else if (turn % 16 == 0)
		decoders[locked]->add(rgb, CODES + 1 - layout);  // 1개면 2개로, 2개면 1개로
	else
		decoders[locked]->add(rgb, layout);

	// 방금 데이터를 낸 규격과 QR 수로 고정한다. 다른 QR 수는 지금보다 많이 나올 때만 바꾼다. 한동안 없으면 고정을 푼다 (보내는 쪽이 바꾼 경우)
	double best = 0;
	std::vector<std::string> done;
	++idle;
	for (int i = 0; i < COUNT; ++i)
	{
		for (int n = 0; n < CODES; ++n)
		{
			const unsigned long got = decoders[i]->received[n] - seen[i][n];
			if (!got)
				continue;
			seen[i][n] += got;
			if (i != locked || n + 1 == layout || got > yield)
			{
				locked = i;
				layout = n + 1;
				yield = got;
				idle = 0;
			}
		}
		for (double p : decoders[i]->get_progress())
			best = std::max(best, p);
		std::vector<std::string> finished = decoders[i]->get_done();
		done.insert(done.end(), finished.begin(), finished.end());
	}
	if (idle > 60)
		locked = -1;

	unsigned long total = 0;
	for (const auto& mode : seen)
		for (unsigned long bytes : mode)
			total += bytes;
	jint values[] = {static_cast<jint>(best * 100), static_cast<jint>(MultiThreadedDecoder::decoded), static_cast<jint>(total)};
	env->SetIntArrayRegion(status, 0, 3, values);

	if (done.empty())
		return nullptr;
	const std::string& name = done.front();
	jbyteArray result = env->NewByteArray(name.size());
	env->SetByteArrayRegion(result, 0, name.size(), reinterpret_cast<const jbyte*>(name.data()));
	return result;
}

JNIEXPORT void JNICALL
Java_app_cimbarrecv_MainActivity_reset(JNIEnv*, jclass)
{
	for (auto& decoder : decoders)
	{
		if (decoder)
			decoder->stop();
		decoder.reset();
	}
	locked = -1;
	layout = 1;
	yield = 0;
	idle = 0;
	std::fill(&seen[0][0], &seen[0][0] + COUNT * CODES, 0);
	MultiThreadedDecoder::decoded = 0;
}

// 반환: 파일을 받는 데 필요한 최소 화면 수. 보낼 수 없는 파일이면 0
JNIEXPORT jint JNICALL
Java_app_cimbarrecv_SendActivity_open(JNIEnv* env, jclass, jbyteArray data, jbyteArray name, jint mode)
{
	outgoingMode = mode;
	outgoing = sender::open(to_string(env, data), to_string(env, name), mode);
	if (!outgoing)
		return 0;
	const unsigned perFrame = cimbar::Config::fountain_chunks_per_frame();  // open()이 mode로 설정해 둔다
	return (outgoing->blocks_required() + perFrame - 1) / perFrame;
}

// rgba: 화면 크기 x4 바이트 direct buffer. codes개를 vertical이면 위아래로, 아니면 가로로 놓는다
JNIEXPORT void JNICALL
Java_app_cimbarrecv_SendActivity_frame(JNIEnv* env, jclass, jobject rgba, jint codes, jboolean vertical)
{
	if (!outgoing)
		return;
	std::vector<cv::Mat> parts;
	for (int i = 0; i < codes; ++i)
	{
		cv::Mat code = sender::next_frame(*outgoing, outgoingMode);
		if (i)  // 간격 = QR 한 변의 1/5 (cimbarsend.py의 GAP, SendActivity의 span과 같다)
			parts.push_back(cv::Mat::zeros(vertical ? code.rows / 5 : code.rows, vertical ? code.cols : code.cols / 5, code.type()));
		parts.push_back(code.clone());
	}
	cv::Mat rgb;
	if (vertical)
		cv::vconcat(parts, rgb);
	else
		cv::hconcat(parts, rgb);
	cv::Mat out(rgb.rows, rgb.cols, CV_8UC4, env->GetDirectBufferAddress(rgba));
	cv::cvtColor(rgb, out, cv::COLOR_RGB2RGBA);
}

JNIEXPORT void JNICALL
Java_app_cimbarrecv_SendActivity_close(JNIEnv*, jclass)
{
	outgoing.reset();
}

}
