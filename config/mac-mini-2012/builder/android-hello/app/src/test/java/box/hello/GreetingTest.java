package box.hello;

import static org.junit.Assert.assertEquals;
import org.junit.Test;

public class GreetingTest {
    @Test public void greets() { assertEquals("hello from the box", MainActivity.greeting()); }
}
