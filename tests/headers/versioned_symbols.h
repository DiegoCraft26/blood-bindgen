int bar(int x) __asm__("bar.v1");
int foo(int x);
int foo(int x) __asm__("foo_v2");
