cmake_minimum_required(VERSION 3.22)
project(cimbarrecv)

set(CMAKE_CXX_FLAGS_RELEASE "${CMAKE_CXX_FLAGS_RELEASE} -O3 -flto=thin")

find_package(OpenCV REQUIRED CONFIG)  # org.opencv:opencv AAR (prefab)
get_target_property(OPENCV_INCLUDES OpenCV::opencv_java4 INTERFACE_INCLUDE_DIRECTORIES)

set(DISABLE_TESTS true)
set(OPENCV_LIBS OpenCV::opencv_java4)
include_directories(${OPENCV_INCLUDES} . libcimbar/src/lib libcimbar/src/third_party_lib)

add_subdirectory(libcimbar)    # 인식 엔진 (MPL 2.0)
add_subdirectory(concurrent)   # cfc의 스레드 풀 (MPL 2.0, 파일 머리말)

add_library(cimbarrecv SHARED jni.cpp)
target_compile_definitions(cimbarrecv PRIVATE ZSTD_STATIC_LINKING_ONLY)
target_link_libraries(cimbarrecv cimb_translator extractor correct_static wirehair zstd ${OPENCV_LIBS} log)
