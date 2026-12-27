// cfc(MIT, LICENSE.cfc)의 MultiThreadedDecoder를 이 앱이 쓰는 만큼만 남겨 고친 것
#pragma once

#include "compression/zstd_decompressor.h"
#include "encoder/Decoder.h"
#include "extractor/Deskewer.h"
#include "extractor/Scanner.h"
#include "fountain/concurrent_fountain_decoder_sink.h"

#include "concurrent/thread_pool.h"
#include <opencv2/opencv.hpp>
#include <algorithm>
#include <atomic>
#include <fstream>

class MultiThreadedDecoder
{
public:
	static constexpr int MAX_CODES = 2;  // 한 화면에 나란히 놓는 cimbar QR 최대 수
	inline static std::atomic<unsigned> decoded{0};  // 해독을 시도한 QR 수 (화면에 표시)
	std::atomic<unsigned long> received[MAX_CODES]{};  // 해독한 바이트 [나눠 읽은 수 - 1] (규격과 배치 자동 인식용)

	MultiThreadedDecoder(std::string data_path, int mode)
		: _mode(mode)
		, _dec(cimbar::Config::ecc_bytes(), cimbar::Config::color_bits())
		, _pool(std::max<int>(std::thread::hardware_concurrency() / 2, 1), 1)
		, _writer(cimbar::Config::temp_conf(mode).fountain_chunk_size(), decompress_on_store<std::ofstream>(data_path, true))
	{
		FountainInit::init();
		_pool.start();
	}

	// codes: 화면에 cimbar QR이 몇 개라고 보고 읽을지. 스레드가 모두 바쁘면 이 영상은 버린다
	bool add(cv::Mat mat, int codes)
	{
		return _pool.try_execute([this, mat, codes] () {
			cimbar::Config::update(_mode);
			if (codes == 1)
			{
				received[0] += decode(mat);
				return;
			}
			// 여러 개는 긴 쪽을 QR 사이의 검은 틈에서 자른다 (QR이 늘어선 방향으로 폰을 길게 들면 영상이 어느 방향이든 그쪽이 길다)
			const bool wide = mat.cols >= mat.rows;
			const int length = wide ? mat.cols : mat.rows, overlap = length / 100;
			const std::vector<int> cuts = gaps(mat, codes);
			unsigned long bytes = 0;  // 한 장의 결과는 한 번에 더한다. 나눠 더하면 배치 자동 인식이 1개짜리와 같은 양으로 본다
			for (int i = 0; i < codes; ++i)
			{
				const int from = std::max(0, cuts[i] - overlap);
				const int size = std::min(length, cuts[i + 1] + overlap) - from;
				bytes += decode(mat(wide ? cv::Rect(from, 0, size, mat.rows) : cv::Rect(0, from, mat.cols, size)));
			}
			received[codes - 1] += bytes;
		});
	}

	void stop()
	{
		_pool.stop();
	}

	std::vector<std::string> get_done() const
	{
		return _writer.get_done();
	}

	std::vector<double> get_progress() const
	{
		return _writer.get_progress();
	}

private:
	// 긴 쪽의 자를 위치 [0, ..., 길이]. 등분점 둘레 ±10%에서 가장 어두운 줄(QR 사이 틈)을 고른다. 조준이 어긋나도 따라간다
	static std::vector<int> gaps(const cv::Mat& mat, int codes)
	{
		const bool wide = mat.cols >= mat.rows;
		cv::Mat gray, profile;
		cv::cvtColor(mat, gray, cv::COLOR_RGB2GRAY);
		cv::reduce(gray, profile, wide ? 0 : 1, cv::REDUCE_AVG, CV_32F);
		profile = profile.reshape(1, 1);
		const int length = profile.cols;
		cv::blur(profile, profile, cv::Size(length / 50 | 1, 1));  // 틈의 가장자리가 아니라 가운데를 고르게
		std::vector<int> cuts{0};
		for (int i = 1; i < codes; ++i)
		{
			const int middle = length * i / codes;
			cv::Point darkest;
			cv::minMaxLoc(profile.colRange(middle - length / 10, middle + length / 10), nullptr, nullptr, &darkest);
			cuts.push_back(middle - length / 10 + darkest.x);
		}
		cuts.push_back(length);
		return cuts;
	}

	static bool extract(const cv::Mat& mat, cv::Mat& img)
	{
		std::vector<Anchor> anchors = Scanner(mat).scan();
		if (anchors.size() < 4)
			return false;
		img = Deskewer().deskew(mat, Corners(anchors));
		return true;
	}

	// 반환: 해독한 바이트 수
	unsigned long decode(const cv::Mat& mat)
	{
		cv::Mat img;
		if (!extract(mat, img))
		{
			// 노출 과다로 흰색이 번지면 앵커의 검정 틈이 사라진다. 어두운 값을 잘라내고 한 번 더 찾는다
			constexpr double BLACK = 140, GAIN = 255 / (255 - BLACK);
			cv::Mat darkened;
			mat.convertTo(darkened, -1, GAIN, -BLACK * GAIN);
			if (!extract(darkened, img))
				return 0;
		}
		unsigned long bytes = _dec.decode_fountain(img, _writer, false, 2);  // 선명화 없음, 색 보정 2
		// 다 못 읽었으면 선명화해서 한 번 더 읽는다. 흐린 영상에서 조각이 더 나온다 (같은 조각은 한 번만 쌓인다)
		if (bytes < cimbar::Config::fountain_chunks_per_frame() * cimbar::Config::fountain_chunk_size())
			bytes = std::max<unsigned long>(bytes, _dec.decode_fountain(img, _writer, true, 2));
		++decoded;
		return bytes;
	}

	int _mode;
	Decoder _dec;
	turbo::thread_pool _pool;
	concurrent_fountain_decoder_sink _writer;
};
