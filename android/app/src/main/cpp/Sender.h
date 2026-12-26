// 파일 → cimbar 화면. PC 송신기(cimbarsend.py)와 같은 규격을 libcimbar 인코더로 만든다.
#pragma once

#include "cimb_translator/Config.h"
#include "encoder/Encoder.h"
#include "fountain/FountainInit.h"

#include <functional>
#include <sstream>
#include <string>

namespace sender {
	// 규격 번호는 cimbarsend.py와 같다. 69 = 큰 칸(libcimbar에 추가), 66 = 중간(Bu), 68 = 작은 칸(B)

	// 실패(압축 후 32MB 초과)면 nullptr
	inline fountain_encoder_stream::ptr open(const std::string& data, const std::string& name, int mode)
	{
		cimbar::Config::update(mode);
		FountainInit::init();
		const size_t chunk = cimbar::Config::fountain_chunk_size();

		cimbar::zstd_compressor<std::stringstream> packed;
		packed.write_header(name.data(), name.size());
		std::istringstream in(data);
		packed.compress(in);

		// Encoder::create_fountain_encoder는 작은 파일을 0으로 채워 화면이 한 색이 되고 읽히지 않는다.
		// cimbarsend.py처럼 네 색이 고루 나오는 0x1b로 채운다.
		size_t size = packed.size();
		if (size < chunk)
		{
			std::string pad(std::max<size_t>(chunk - size + 1, 9) - 8, '\x1b');
			std::string frame(pad.size() + 8, '\0');
			const size_t written = ZSTD_writeSkippableFrame(&frame[0], frame.size(), pad.data(), pad.size(), 0);
			static_cast<std::stringstream&>(packed).write(frame.data(), written);  // packed.write는 압축해 버린다
		}

		const uint8_t id = std::hash<std::string>{}(data) & 0x7F;  // 같은 파일을 다시 보내면 이어 받는다
		auto stream = fountain_encoder_stream::create(packed, chunk, id);
		if (!stream->good() or stream->blocks_required() > 62000)
			return nullptr;
		return stream;
	}

	// 다음 화면 (RGB). 69는 448x394, 66은 736x637, 68은 1024x1024
	inline cv::Mat next_frame(fountain_encoder_stream& stream, int mode)
	{
		cimbar::Config::update(mode);
		if (stream.block_count() > std::min(stream.blocks_required() * 8, 65000u))  // 블록 번호는 16비트
			stream.restart();
		return *Encoder().encode_next(stream);
	}
}
