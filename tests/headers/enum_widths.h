// skipped: get_state: type enum state
enum state;
int get_state(enum state *s);
enum big { BIG = 0x1ffffffffLL };
enum big same(enum big b);
