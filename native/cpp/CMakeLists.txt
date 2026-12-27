cmake_minimum_required(VERSION 3.24)
project(rx_media VERSION 1.0.0 LANGUAGES CXX)

option(RX_SANITIZE "Build with address and undefined-behaviour sanitizers (GCC/Clang on Linux)" OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release)
endif()

# Warnings, hardening and linking are the same for everything built here.
function(rx_options name)
  target_include_directories(${name} PRIVATE include)
  target_compile_features(${name} PRIVATE cxx_std_20)
  set_target_properties(${name} PROPERTIES CXX_EXTENSIONS OFF)
  if(MSVC)
    target_compile_options(${name} PRIVATE /W4 /WX /permissive- /guard:cf /utf-8)
  else()
    target_compile_options(${name} PRIVATE -Wall -Wextra -Wconversion -Wshadow -Werror)
    target_compile_definitions(${name} PRIVATE _GLIBCXX_ASSERTIONS)
    if(MINGW)
      # No extra runtime DLLs: everything must start on a PC without MinGW.
      target_link_options(${name} PRIVATE -static -static-libgcc -static-libstdc++)
    endif()
    if(RX_SANITIZE)
      target_compile_options(${name} PRIVATE -fsanitize=address,undefined -fno-omit-frame-pointer)
      target_link_options(${name} PRIVATE -fsanitize=address,undefined)
    endif()
  endif()
endfunction()

# Checks that are called for every file: a library inside the application.
add_library(rx_media SHARED src/jpeg_check.cpp src/signature_scan.cpp)
set_target_properties(rx_media PROPERTIES PREFIX "" CXX_VISIBILITY_PRESET hidden)
rx_options(rx_media)

# The long search for the pieces of a split photo: a program of its own.
add_executable(rx_rebuild src/jpeg_rebuild.cpp src/rebuild_main.cpp)
rx_options(rx_rebuild)

enable_testing()
foreach(name jpeg_check signature_scan)
  add_executable(${name}_test tests/${name}_test.cpp)
  rx_options(${name}_test)
  target_link_libraries(${name}_test PRIVATE rx_media)
  add_test(NAME ${name} COMMAND ${name}_test)
endforeach()

add_executable(jpeg_rebuild_test tests/jpeg_rebuild_test.cpp src/jpeg_rebuild.cpp)
rx_options(jpeg_rebuild_test)
add_test(NAME jpeg_rebuild COMMAND jpeg_rebuild_test)
