NASM ?= nasm
IMAGE := snake.bin

all: $(IMAGE)

$(IMAGE): snake.asm
	$(NASM) -f bin snake.asm -o $(IMAGE)
	@echo "size: $$(wc -c < $(IMAGE)) bytes (must be 512)"
	@test $$(wc -c < $(IMAGE)) -eq 512

test: $(IMAGE)
	python3 test/boot_test.py $(IMAGE)

clean:
	rm -f $(IMAGE) snake.lst

.PHONY: all test clean
