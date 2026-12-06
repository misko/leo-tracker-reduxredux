CXX ?= c++
STUDY_CXXFLAGS = -O3 -std=c++17 -fPIC -shared

.PHONY: all
all: inference/score.so alias/robust.so box50/student/integrate.so box50/robust/bounded.so

inference/score.so: inference/score.cpp
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(STUDY_CXXFLAGS) $< $(LDFLAGS) -o $@

alias/robust.so: alias/robust.cpp
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(STUDY_CXXFLAGS) $< $(LDFLAGS) -o $@

box50/student/integrate.so: box50/student/integrate.cpp
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(STUDY_CXXFLAGS) $< $(LDFLAGS) -o $@

box50/robust/bounded.so: box50/robust/box_mode.cpp alias/robust.so
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) $(STUDY_CXXFLAGS) $< $(LDFLAGS) -Lalias -Wl,-rpath,'$$ORIGIN/../../alias' -l:robust.so -o $@
